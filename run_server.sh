#!/bin/bash
cd /mnt/sda2/Work/Projects/yandex_wiki_agent

# Указываем путь к папке .cache внутри вашего проекта или домашней папки
export PLAYWRIGHT_BROWSERS_PATH="/home/peter/.cache/ms-playwright"

source venv/bin/activate
exec python server.py
