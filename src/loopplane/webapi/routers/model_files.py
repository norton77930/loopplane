"""Model Files routes for the WebAPI app factory."""

from __future__ import annotations

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
)
from fastapi.responses import JSONResponse

from loopplane.webapi.auth import (
    Principal,
)
from loopplane.webapi.models import (
    ModelInfo,
    UploadResult,
)
from loopplane.webapi.routers.context import RouterState
from loopplane.webapi.uploads import UploadTooLarge


def build_router(state: RouterState) -> APIRouter:
    router = APIRouter(prefix=state.api_prefix)
    catalog = state.catalog
    uploads = state.uploads
    require = state.require

    # --- 028: model catalog + file uploads ----------------------------------

    @router.get("/models")
    async def list_models(
        principal: Principal = Depends(require),
    ) -> list[ModelInfo]:
        return [
            ModelInfo(
                id=mid,
                label=entry.label,
                accepts_media=entry.accepts_media,
                supports_structured_output=entry.supports_structured_output,
            )
            for mid, entry in catalog.items()
        ]

    @router.post("/uploads", response_model=UploadResult)
    async def upload_file(
        request: Request,
        name: str = "upload",
        principal: Principal = Depends(require),
    ) -> UploadResult | JSONResponse:
        if uploads is None:
            raise HTTPException(status_code=404, detail="uploads not configured")

        limit = uploads.max_bytes

        def too_large() -> JSONResponse:
            # ``detail`` stays as it was; ``max_bytes`` lets a client name the limit.
            return JSONResponse(
                status_code=413,
                content={"detail": "upload too large", "max_bytes": limit},
            )

        # Read incrementally and stop once the limit is crossed, so an oversize
        # upload is never buffered whole before the store's own size check.
        received = bytearray()
        async for chunk in request.stream():
            received.extend(chunk)
            if len(received) > limit:
                return too_large()
        data = bytes(received)
        try:
            stored = uploads.save(principal.id, name, data)
        except UploadTooLarge:
            return too_large()
        return UploadResult(reference=stored.reference, name=stored.name)

    return router
