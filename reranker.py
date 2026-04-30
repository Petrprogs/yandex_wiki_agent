import requests
from config import RERANKER_TYPE, RERANKER_MODEL, RERANKER_SERVER_URL

class Reranker:
    def __init__(self):
        self.type = RERANKER_TYPE
        if self.type == "local_cross_encoder":
            from sentence_transformers import CrossEncoder
            self.model = CrossEncoder(RERANKER_MODEL, cache_folder="embeddings")

    def rerank(self, query, documents):
        """
        documents: list of dict с полями 'text', ...
        Возвращает отсортированные документы с добавленным 'rerank_score'.
        """
        if not documents:
            return documents

        if self.type == "local_cross_encoder":
            pairs = [[query, doc['text']] for doc in documents]
            scores = self.model.predict(pairs)
            for doc, score in zip(documents, scores):
                doc['rerank_score'] = float(score)
            return sorted(documents, key=lambda x: x['rerank_score'], reverse=True)

        elif self.type == "fastapi_server":
            try:
                resp = requests.post(RERANKER_SERVER_URL, json={
                    "query": query,
                    "documents": [doc['text'] for doc in documents]
                }, timeout=5)
                if resp.status_code == 200:
                    results = resp.json()["results"]
                    # results: [{score, text}, ...]
                    text2doc = {doc['text']: doc for doc in documents}
                    ranked = []
                    for r in results:
                        if r['text'] in text2doc:
                            doc = text2doc[r['text']]
                            doc['rerank_score'] = r['score']
                            ranked.append(doc)
                    return ranked
                else:
                    print(f"Reranker server error: {resp.status_code}")
                    return documents
            except Exception as e:
                print(f"Reranker server unreachable: {e}")
                return documents
        else:
            return documents

reranker = Reranker()