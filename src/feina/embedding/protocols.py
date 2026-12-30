import json
from urllib.parse import quote


async def post(client, url, body, headers):
    async with client.stream("POST", url, json=body, headers=headers) as res:
        res.raise_for_status()
        data = bytearray()
        async for chunk in res.aiter_bytes(chunk_size=65536):
            if len(data) + len(chunk) > 16 * 1024 * 1024:
                raise ValueError("向量响应过大")
            data.extend(chunk)
    return json.loads(data)


def bearer(key):
    return {"Authorization": "Bearer " + key} if key else {}


async def compatible(client, route, key, texts):
    body = {"model": route.model, "input": texts, "encoding_format": "float"}
    if route.dimensions is not None:
        body["dimensions"] = route.dimensions
    payload = await post(client, route.url + "/embeddings", body, bearer(key))
    indexed = {}
    for item in payload["data"]:
        index = item["index"]
        if type(index) is not int or index in indexed:
            raise ValueError("向量服务返回的索引无效")
        indexed[index] = item["embedding"]
    if set(indexed) != set(range(len(texts))):
        raise ValueError("向量服务返回的索引或数量不匹配")
    return [indexed[index] for index in range(len(texts))]


async def gemini(client, route, key, texts):
    model = route.model.removeprefix("models/")
    target = f"{route.url}/models/{quote(model, safe='')}:batchEmbedContents"
    requests = [
        {"model": "models/" + model, "content": {"parts": [{"text": text}]}} for text in texts
    ]
    if route.dimensions is not None:
        for request in requests:
            request["outputDimensionality"] = route.dimensions
    payload = await post(client, target, {"requests": requests}, {"x-goog-api-key": key})
    return [item["values"] for item in payload["embeddings"]]


async def ollama(client, route, key, texts):
    body = {"model": route.model, "input": texts, "truncate": False}
    if route.dimensions is not None:
        body["dimensions"] = route.dimensions
    return (await post(client, route.url + "/api/embed", body, bearer(key)))["embeddings"]
