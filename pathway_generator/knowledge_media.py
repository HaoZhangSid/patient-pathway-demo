"""Small local image upload endpoint for maintained patient knowledge."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, UploadFile

from .config import ROOT


MAX_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_TYPES = {
    "image/jpeg": ("jpg", b"\xff\xd8\xff"),
    "image/png": ("png", b"\x89PNG\r\n\x1a\n"),
    "image/gif": ("gif", b"GIF8"),
    "image/webp": ("webp", b"RIFF"),
}


def create_knowledge_media_router(media_root: Path | None = None) -> APIRouter:
    router = APIRouter()
    destination = media_root or ROOT / "data" / "knowledge" / "media"

    @router.post("/media")
    async def upload_image(file: UploadFile = File(...)):
        content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
        image_type = _IMAGE_TYPES.get(content_type)
        if image_type is None:
            raise HTTPException(415, "请选择 JPEG、PNG、GIF 或 WebP 图片。")
        extension, signature = image_type
        content = await file.read(MAX_IMAGE_BYTES + 1)
        if not content:
            raise HTTPException(422, "图片文件是空的。")
        if len(content) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "图片不能超过 5 MB。")
        if not content.startswith(signature):
            raise HTTPException(415, "文件内容与图片格式不一致。")
        if content_type == "image/webp" and (len(content) < 12 or content[8:12] != b"WEBP"):
            raise HTTPException(415, "文件内容与 WebP 格式不一致。")

        destination.mkdir(parents=True, exist_ok=True)
        filename = f"{uuid4().hex}.{extension}"
        path = destination / filename
        path.write_bytes(content)
        title = Path(file.filename or "patient-image").stem[:120] or "患者说明图片"
        return {"url": f"/knowledge-media/{filename}", "title": title, "media_type": content_type}

    return router
