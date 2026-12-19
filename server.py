#!/usr/bin/env python3
import asyncio
import json
import logging
import os
from typing import Any, Dict, List

from mcp.server import Server, NotificationOptions
from mcp.server.models import InitializationOptions
import mcp.server.stdio
import mcp.types as types

# Import your existing modules
from wiki_api import search, fetch_page, parse_headings, get_section_by_title
from yandex_auth import YandexWikiHeaders
from wiki_worker import WikiBridge, bridge_from_env, get_bridge, set_bridge

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("wiki-mcp-server")

# Global headers instance – we'll initialize it once when the server starts
headers = None


def init_auth():
    """Initialize YandexWikiHeaders and fetch valid headers (playwright transport)."""
    global headers
    yandex_headers = YandexWikiHeaders()
    headers = yandex_headers.get_headers()
    if not headers:
        raise RuntimeError("Failed to obtain Yandex Wiki headers.")
    logger.info("Authentication headers obtained successfully.")


def transport_mode() -> str:
    return os.getenv("WIKI_TRANSPORT", "worker").lower()


async def start_transport():
    """Start the selected transport.

    worker (default): localhost WebSocket bridge for the browser extension —
    no browser window, no captured headers; the user's own logged-in browser
    session does the requests. playwright: legacy captured-headers path.
    """
    if transport_mode() == "worker":
        bridge = bridge_from_env()
        set_bridge(bridge)
        try:
            await bridge.start()
        except Exception as e:
            # Keep the MCP server alive: tools will report the bridge error
            # instead of the whole server failing to start.
            logger.error(f"Worker bridge failed to start: {e}")
        return bridge
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, init_auth)
    return None


# Tool implementations (synchronous wrappers)
def search_wiki(
    query: str,
    page_size: int = 10,
    order_by: str = "relevancy",
    cluster: str | None = None,
) -> List[Dict[str, Any]]:
    """Call the original search function and return results."""
    results = search(
        query,
        page_id=1,
        page_size=page_size,
        order_by=order_by,
        highlight=True,
        cluster=cluster,
    )
    pages = [item for item in results if item.get("type") == "page"]
    logger.info(f"Search for '{query}' returned {len(pages)} pages.")
    return pages


def fetch_wiki_page(url: str) -> str:
    """Fetch a wiki page and return its title, url, and body (Markdown)."""
    page_data = fetch_page(url)
    logger.info(f"Fetched page from {url}")
    return page_data


# MCP server setup
async def main():
    bridge = await start_transport()

    # Create the MCP server
    server = Server("yandex-wiki-mcp")

    @server.list_tools()
    async def handle_list_tools() -> List[types.Tool]:
        return [
            types.Tool(
                name="search_wiki",
                description="Search Yandex Wiki for articles matching a query. Returns a list of pages with metadata. "
                "Use cluster to scope the search to a specific page subtree (a page slug/path), and order_by "
                "'modified_date' to prefer recently updated documents. "
                "Requires the browser-extension worker (or WIKI_TRANSPORT=playwright).",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query string",
                        },
                        "page_size": {
                            "type": "integer",
                            "description": "Number of results to return (max 50, default 10)",
                            "default": 10,
                        },
                        "order_by": {
                            "type": "string",
                            "description": "Sort order: 'relevancy' (default), 'modified_date', or 'creation_date'",
                            "enum": ["relevancy", "modified_date", "creation_date"],
                            "default": "relevancy",
                        },
                        "cluster": {
                            "type": "string",
                            "description": "Optional slug/path of a parent page (cluster) to restrict the search to its subtree",
                        },
                    },
                    "required": ["query"],
                },
            ),
            types.Tool(
                name="fetch_wiki_page",
                description="Fetch the full content of a Yandex Wiki page by its URL. Returns body in Markdown.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "The absolute or relative URL of the wiki page. E.g., '/foo/bar' or 'https://wiki.yandex.ru/foo/bar'",
                        },
                    },
                    "required": ["url"],
                },
            ),
            types.Tool(
                name="search_page_content",
                description="Search for a substring or regex inside a Yandex Wiki page. Returns matching lines with surrounding context.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL of the page"},
                        "query": {
                            "type": "string",
                            "description": "Search string (case-insensitive)",
                        },
                        "context_lines": {
                            "type": "integer",
                            "description": "Number of context lines before and after each match",
                            "default": 2,
                        },
                    },
                    "required": ["url", "query"],
                },
            ),
            types.Tool(
                name="get_page_outline",
                description="Get the table of contents (headings) of a wiki page. Returns a list of headings with their levels (1-6). Use this to understand the structure of a page before fetching specific sections.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL of the page (absolute or relative)",
                        }
                    },
                    "required": ["url"],
                },
            ),
            types.Tool(
                name="wiki_worker_status",
                description="Check the browser-extension worker connection and current transport. "
                "Call this when wiki tools fail with 'extension not connected' to diagnose whether "
                "the browser/extension is online before retrying.",
                inputSchema={
                    "type": "object",
                    "properties": {},
                },
            ),
            types.Tool(
                name="get_page_section",
                description="Retrieve a specific section of a wiki page by its heading title. Returns the content of that section (including subsections) until the next heading of the same or higher level. Use this to get only relevant parts of a long page.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL of the page"},
                        "title": {
                            "type": "string",
                            "description": "Heading title to search for (case-insensitive)",
                        },
                        "fuzzy": {
                            "type": "boolean",
                            "description": "If true (default), finds first heading containing the title; if false, exact match required.",
                            "default": True,
                        },
                    },
                    "required": ["url", "title"],
                },
            ),
        ]

    @server.call_tool()
    async def handle_call_tool(
        name: str, arguments: Dict[str, Any]
    ) -> List[types.TextContent | types.ImageContent | types.EmbeddedResource]:
        try:
            if name == "search_wiki":
                query = arguments.get("query")
                if not query:
                    raise ValueError("Missing 'query' argument")
                page_size = arguments.get("page_size", 10)
                order_by = arguments.get("order_by", "relevancy")
                cluster = arguments.get("cluster")

                loop = asyncio.get_event_loop()
                results = await loop.run_in_executor(
                    None, search_wiki, query, page_size, order_by, cluster
                )
                return [
                    types.TextContent(
                        type="text",
                        text=json.dumps(results, ensure_ascii=False),
                    )
                ]

            elif name == "fetch_wiki_page":
                url = arguments.get("url")
                if not url:
                    raise ValueError("Missing 'url' argument")

                loop = asyncio.get_event_loop()
                page_data = await loop.run_in_executor(None, fetch_wiki_page, url)

                return [types.TextContent(type="text", text=page_data)]
            elif name == "search_page_content":
                url = arguments["url"]
                query = arguments["query"]
                context = arguments.get("context_lines", 2)
                # В executor: иначе блокируем event loop (а в worker-режиме
                # call_sync ещё и ждёт тот же loop — был бы дедлок).
                loop = asyncio.get_event_loop()
                body = await loop.run_in_executor(None, fetch_page, url)
                lines = body.splitlines()
                result = []
                for i, line in enumerate(lines):
                    if query.lower() in line.lower():
                        start = max(0, i - context)
                        end = min(len(lines), i + context + 1)
                        snippet = "\n".join(lines[start:end])
                        result.append(f"--- lines {start+1}-{end} ---\n{snippet}")
                if not result:
                    output = "No matches found."
                else:
                    output = "\n\n".join(result)
                return [types.TextContent(type="text", text=output)]
            
            elif name == "get_page_outline":
                url = arguments.get("url")
                if not url:
                    raise ValueError("Missing 'url' argument")
                loop = asyncio.get_event_loop()
                md = await loop.run_in_executor(None, fetch_page, url)
                headings = parse_headings(md)
                return [
                    types.TextContent(
                        type="text",
                        text=json.dumps(headings, ensure_ascii=False)
                    )
                ]

            elif name == "get_page_section":
                url = arguments.get("url")
                title = arguments.get("title")
                fuzzy = arguments.get("fuzzy", True)
                if not url or not title:
                    raise ValueError("Missing 'url' or 'title' arguments")
                loop = asyncio.get_event_loop()
                md = await loop.run_in_executor(None, fetch_page, url)
                section = get_section_by_title(md, title, fuzzy)
                if section is None:
                    return [
                        types.TextContent(
                            type="text",
                            text=f"Section with title containing '{title}' not found."
                        )
                    ]
                return [types.TextContent(type="text", text=section)]

            elif name == "wiki_worker_status":
                if transport_mode() == "worker":
                    status = get_bridge().status()
                else:
                    status = {"transport": "playwright", "connected": headers is not None}
                return [
                    types.TextContent(
                        type="text",
                        text=json.dumps(status, ensure_ascii=False),
                    )
                ]

            else:
                raise ValueError(f"Unknown tool: {name}")

        except Exception as e:
            logger.error(f"Error handling tool {name}: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    # Run the server using stdio transport
    try:
        async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                InitializationOptions(
                    server_name="yandex-wiki-mcp",
                    server_version="0.2.0",
                    capabilities=server.get_capabilities(
                        notification_options=NotificationOptions(),
                        experimental_capabilities={},
                    ),
                ),
            )
    finally:
        if bridge is not None:
            await bridge.stop()


if __name__ == "__main__":
    asyncio.run(main())
