"""Section 7.5: embeddings and multimodal input.

Run:  python -m ch07_foundry.embeddings_multimodal path/to/diagram.png
"""
import base64
import math
import mimetypes
import sys

from common.settings import get_settings


def embed(client, texts: list[str], model: str, dimensions: int) -> list[list[float]]:
    """Batch embedding. text-embedding-3 models accept `dimensions` to shorten vectors."""
    out = client.embeddings.create(model=model, input=texts, dimensions=dimensions)
    return [d.embedding for d in sorted(out.data, key=lambda d: d.index)]


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def image_part(path: str) -> dict:
    """Inline an image as a data URL. For large or reused images, pass an https URL instead."""
    mime = mimetypes.guess_type(path)[0] or "image/png"
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    return {"type": "input_image", "image_url": f"data:{mime};base64,{b64}", "detail": "auto"}


def describe_image(client, model: str, path: str) -> str:
    resp = client.responses.create(
        model=model,
        input=[{"role": "user", "content": [
            {"type": "input_text", "text": "List every Azure service in this architecture diagram "
                                           "and any security issue you can see."},
            image_part(path),
        ]}],
        max_output_tokens=500,
    )
    return resp.output_text


if __name__ == "__main__":
    from common.clients import openai_client

    s, c = get_settings(), openai_client()
    q, d1, d2 = embed(c, ["How do I rotate a Key Vault secret?",
                          "Key Vault secret rotation with Event Grid",
                          "Container Apps scaling rules"], s.embed_deployment, s.embed_dimensions)
    print(f"related: {cosine(q, d1):.3f}  unrelated: {cosine(q, d2):.3f}  dims: {len(q)}")
    if len(sys.argv) > 1:
        print(describe_image(c, s.chat_deployment, sys.argv[1]))
