"""MAIRA provider consumed by ict ImageInferenceClient; no M2 database copy."""
import base64
import binascii
import hashlib
import io
import os
import secrets
import tempfile
import warnings
from uuid import uuid4
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Request, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_BYTES = 8 * 1024 * 1024
MAX_BASE64 = 4 * ((MAX_BYTES + 2) // 3)

class BodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        from fastapi.responses import JSONResponse
        body = bytearray()
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            body.extend(message.get('body', b''))
            if len(body) > 12 * 1024 * 1024:
                return await JSONResponse({'code': 'REQUEST_TOO_LARGE'}, status_code=413)(scope, receive, send)
            if not message.get('more_body', False):
                break
        sent = False
        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
            return await receive()
        await self.app(scope, replay, send)

class ProviderRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    model: str = Field(min_length=1, max_length=200)
    source_id: str = Field(min_length=1, max_length=128)
    source_name: str | None = Field(default=None, min_length=1, max_length=256)
    image_base64: str = Field(min_length=1, max_length=MAX_BASE64)
    mime_type: Literal['image/png', 'image/jpeg', 'image/webp']

    @field_validator('source_id', 'source_name')
    @classmethod
    def printable(cls, value):
        if value is not None and (not value.strip() or any(ord(c) < 32 for c in value)):
            raise ValueError('Invalid source metadata')
        return value

class Finding(BaseModel):
    finding_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=2000)
    polarity: Literal['positive', 'negative', 'uncertain']

class ProviderResponse(BaseModel):
    model: str
    model_version: str
    findings: list[Finding]

bearer = HTTPBearer(auto_error=False)

def authorize_provider(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    expected = os.environ.get('M1_PROVIDER_API_KEY_SHA256', '')
    if len(expected) != 64 or any(c not in '0123456789abcdef' for c in expected):
        raise HTTPException(503, 'PROVIDER_AUTH_NOT_CONFIGURED')
    value = credentials.credentials if credentials else ''
    if not value or not secrets.compare_digest(hashlib.sha256(value.encode()).hexdigest(), expected):
        raise HTTPException(401, 'UNAUTHORIZED')

def run_upload(service, payload):
    if payload.model != 'microsoft/maira-2':
        raise HTTPException(422, 'MODEL_NOT_SUPPORTED')
    if service.mode != 'maira' or not service.engine or not service.engine.ready:
        raise HTTPException(503, 'MODEL_NOT_READY')
    try:
        data = base64.b64decode(payload.image_base64, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, 'INPUT_BASE64_INVALID') from None
    if len(data) > MAX_BYTES:
        raise HTTPException(413, 'INPUT_TOO_LARGE')
    if not data:
        raise HTTPException(422, 'INPUT_EMPTY')
    # Decode pixels and verify format instead of trusting MIME or source_name.
    from PIL import Image
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                expected = {'image/png': 'PNG', 'image/jpeg': 'JPEG', 'image/webp': 'WEBP'}[payload.mime_type]
                if image.format != expected or image.width * image.height > 25_000_000 or getattr(image, 'n_frames', 1) != 1:
                    raise ValueError('Invalid image')
                image.load()
                pixels = image.convert('RGB')
    except Exception:
        raise HTTPException(422, 'IMAGE_INVALID') from None
    if not service.lock.acquire(blocking=False):
        pixels.close()
        raise HTTPException(429, 'GPU_BUSY', headers={'Retry-After': '10'})
    image_path = None
    try:
        # The existing engine accepts a filename within its own image root.
        candidate = Path(service.engine.image_dir) / ('m1-upload-' + uuid4().hex + '.png')
        with candidate.open('xb') as file:
            image_path = candidate
            pixels.save(file, format='PNG')
        result = service.engine.generate(frontal_image_id=image_path.name, grounded=False)
        text = result.get('findings')
        if not isinstance(text, str) or not text.strip() or '\x00' in text or len(text) > 2000:
            raise HTTPException(502, 'MODEL_RESPONSE_INVALID')
        # A report can mix positive and negative statements. Preserve it intact
        # and explicitly leave polarity unresolved until semantic extraction exists.
        finding_id = 'report-' + hashlib.sha256(text.encode()).hexdigest()[:24]
        return ProviderResponse(model=payload.model, model_version=service.version,
            findings=[Finding(finding_id=finding_id, text=text, polarity='uncertain')])
    finally:
        pixels.close()
        if image_path is not None:
            image_path.unlink(missing_ok=True)
        service.lock.release()

router = APIRouter()

@router.post('/provider/infer', response_model=ProviderResponse,
             operation_id='maira_provider_infer', dependencies=[Depends(authorize_provider)])
def infer(payload: ProviderRequest, request: Request):
    return run_upload(request.app.state.images, payload)
