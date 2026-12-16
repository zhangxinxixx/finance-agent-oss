"""Frontend compatibility and static asset routes extracted from the main entrypoint."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.convertors import PathConvertor, register_url_convertor

from apps.api.services import frontend_compat_service

router = APIRouter()


@router.get("/assets/{asset_path:path}")
def serve_frontend_asset(asset_path: str) -> FileResponse:
    asset = frontend_compat_service.resolve_frontend_asset(asset_path)
    if asset is None:
        raise HTTPException(status_code=404, detail="Frontend asset not found")
    return FileResponse(asset)


@router.get("/fonts/{family}/{name}.woff2", include_in_schema=False)
def serve_frontend_font(family: str, name: str) -> FileResponse:
    font = frontend_compat_service.resolve_frontend_asset(f"{family}/{name}.woff2", folder="fonts")
    if font is None:
        raise HTTPException(status_code=404, detail="Frontend font not found")
    return FileResponse(font, media_type="font/woff2")


@router.get("/favicon.svg")
def serve_frontend_favicon() -> FileResponse:
    asset = frontend_compat_service.resolve_frontend_root_asset("favicon.svg")
    if asset is None:
        raise HTTPException(status_code=404, detail="Frontend favicon not found")
    return FileResponse(asset, media_type="image/svg+xml")


class FrontendPageConvertor(PathConvertor):
    # Keep backend namespaces out of route matching, including method and slash redirects.
    regex = (
        r"(?!(?:api|assets|docs|redoc|openapi\.json|tasks|health|ready|dashboard/system-status)(?:/|$))"
        r"(?!.*\.[^/]+/?$).*"
    )


register_url_convertor("frontend_page", FrontendPageConvertor())


@router.get("/{page:frontend_page}", include_in_schema=False)
def serve_frontend_page(page: str, request: Request):
    path = "/" + page
    if request.url.query:
        path += "?" + request.url.query
    return frontend_compat_service.serve_frontend_entry(path)
