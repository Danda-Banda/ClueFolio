from __future__ import annotations

import base64
import io
import json
import os
import secrets
import zipfile
from pathlib import Path, PureWindowsPath

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .analyzer import analyse

APP_VERSION = "1.3.1"
MAX_UPLOAD = 25 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED = 180 * 1024 * 1024
MAX_ZIP_FILES = 4000

app = FastAPI(title="ClueFolio", version=APP_VERSION,
              description="Free presentation provenance and source-audit assistant")
BASE = Path(__file__).parent
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.middleware("http")
async def security_and_optional_auth(request: Request, call_next):
    user, password = os.getenv("CLUEFOLIO_USER", os.getenv("SLIDEPROOF_USER")), os.getenv("CLUEFOLIO_PASSWORD", os.getenv("SLIDEPROOF_PASSWORD"))
    require_auth = os.getenv("CLUEFOLIO_REQUIRE_AUTH", os.getenv("SLIDEPROOF_REQUIRE_AUTH", "false")).lower() == "true"
    if require_auth and not (user and password) and request.url.path != "/health":
        return Response("Authentication is not configured. Set CLUEFOLIO_USER and CLUEFOLIO_PASSWORD.", status_code=503)
    if user and password and request.url.path != "/health":
        auth = request.headers.get("authorization", "")
        valid = False
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:], validate=True).decode("utf-8")
                supplied_user, supplied_password = decoded.split(":", 1)
                valid = secrets.compare_digest(supplied_user, user) and secrets.compare_digest(supplied_password, password)
            except Exception:
                valid = False
        if not valid:
            return Response("Authentication required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="ClueFolio"'})
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    return response


def validate_upload(name: str, data: bytes):
    suffix = Path(name).suffix.lower()
    if suffix not in (".pptx", ".pdf"):
        raise HTTPException(400, "Nahraj soubor PPTX nebo PDF.")
    if not data:
        raise HTTPException(400, "Soubor je prázdný.")
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise HTTPException(400, "Soubor nemá platnou PDF signaturu.")
    else:
        if not data.startswith(b"PK\x03\x04"):
            raise HTTPException(400, "Soubor nemá platnou PPTX/ZIP signaturu.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if len(infos) > MAX_ZIP_FILES or sum(x.file_size for x in infos) > MAX_ZIP_UNCOMPRESSED:
                    raise HTTPException(413, "Prezentace má příliš mnoho nebo příliš velké vnitřní soubory.")
                if "[Content_Types].xml" not in archive.namelist() or "ppt/presentation.xml" not in archive.namelist():
                    raise HTTPException(400, "ZIP soubor neobsahuje platnou strukturu PowerPointu.")
        except zipfile.BadZipFile:
            raise HTTPException(400, "Soubor PPTX je poškozený nebo neplatný.")


@app.get("/", response_class=HTMLResponse)
async def home():
    return (BASE / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/health")
async def health():
    return {"status": "ok", "app": "ClueFolio", "version": APP_VERSION}


@app.post("/api/analyse")
async def analyse_file(file: UploadFile = File(...)):
    name = Path(file.filename or "presentation").name
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Maximální velikost souboru je 25 MB.")
    validate_upload(name, data)
    try:
        report, images = analyse(name, data)
        for row, raw in zip(report["images"], images):
            row["download_data"] = "data:" + row.get("content_type", "application/octet-stream") + ";base64," + base64.b64encode(raw["data"]).decode()
        return JSONResponse(report)
    except HTTPException:
        raise
    except Exception as exc:
        # Do not leak tracebacks, paths or internals to the public client.
        raise HTTPException(422, "Soubor se nepodařilo zpracovat. Zkontroluj, zda není poškozený nebo chráněný heslem.") from exc


@app.post("/api/export")
async def export_report(request: Request):
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(400, "Neplatný JSON reportu.")
    report = payload.get("report") if isinstance(payload, dict) else None
    if not isinstance(report, dict) or report.get("app") != "ClueFolio":
        raise HTTPException(400, "Chybí platný ClueFolio report.")
    if len(json.dumps(report, ensure_ascii=False)) > 45 * 1024 * 1024:
        raise HTTPException(413, "Report je příliš velký pro export.")

    memory = io.BytesIO()
    with zipfile.ZipFile(memory, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("cluefolio-report.json", json.dumps(report, ensure_ascii=False, indent=2))
        lines = ["# ClueFolio – auditní report", "", f"Soubor: {report.get('filename', '')}",
                 f"SHA-256: {report.get('file_sha256', '')}", f"Datum: {report.get('generated_at', '')}", "",
                 "## Souhrn", ""]
        for key, value in report.get("summary", {}).items():
            lines.append(f"- {key}: {value}")
        lines += ["", "## Vnitřní podobnost snímků", ""]
        similarity = report.get("internal_similarity", {})
        lines.append("Metoda: " + str(similarity.get("method", "")))
        for item in similarity.get("pairs", []):
            lines.append(f"- Snímek {item.get('slide_a')} ↔ {item.get('slide_b')}: {item.get('overlap_percent')} % překryv")
        for item in similarity.get("repeated_sentences", []):
            lines.append(f"- Opakovaná věta na snímcích {item.get('slides')}: {item.get('sentence')}")
        lines += ["", "## URL", ""]
        for item in report.get("urls", []):
            lines.append(f"- [{item.get('status')}] {item.get('url')} — {item.get('detail', '')}")
        lines += ["", "## DOI", ""]
        for item in report.get("dois", []):
            lines.append(f"- [{item.get('status')}] {item.get('doi')} — {item.get('title', item.get('detail', ''))}")
        lines += ["", "## Bibliografie – pracovní návrh ISO 690", ""]
        lines.extend("- " + entry for entry in report.get("bibliography", []))
        lines += ["", "## Tvrzení vyžadující kontrolu", ""]
        for item in report.get("claims", []):
            lines.append(f"- Snímek {item.get('slide')}: {item.get('claim')}")
            for evidence in item.get("evidence", []):
                lines.append(f"  - OpenAlex kandidát: {evidence.get('title')} ({evidence.get('year')}) {evidence.get('url') or ''}")
            for evidence in item.get("bibliographic_candidates", []):
                lines.append(f"  - Crossref kandidát: {evidence.get('title')} | překryv metadat {evidence.get('query_overlap_percent', '—')} % | {evidence.get('url') or ''}")
            for evidence in item.get("web_matches", []):
                lines.append(f"  - Web kandidát: {evidence.get('title')} | překryv úryvku {evidence.get('query_overlap_percent', '—')} % | {evidence.get('url') or ''}")
        lines += ["", "## Obrázky", ""]
        for item in report.get("images", []):
            lines.append(f"- Snímek {item.get('slide')}: {item.get('name')} | SHA-256: {item.get('sha256')} | pHash: {item.get('perceptual_hash')}")
            for source in item.get("source_candidates", []):
                lines.append(f"  - Možná zdrojová stopa ({source.get('strength')}): {source.get('url')}")
        lines += ["", "## Omezení", ""]
        lines.extend("- " + item for item in report.get("limitations", []))
        archive.writestr("audit-report.md", "\n".join(lines))
        for index, item in enumerate(report.get("images", []), 1):
            data_url = item.get("download_data", "")
            if ";base64," in data_url:
                try:
                    raw = base64.b64decode(data_url.split(";base64,", 1)[1], validate=True)
                    raw_name = str(item.get("name", f"image-{index}.bin"))
                    safe_name = PureWindowsPath(raw_name).name
                    safe_name = Path(safe_name).name or f"image-{index}.bin"
                    archive.writestr(f"images/{index:03d}-{safe_name}", raw)
                except Exception:
                    continue
    memory.seek(0)
    return StreamingResponse(memory, media_type="application/zip",
                             headers={"Content-Disposition": 'attachment; filename="cluefolio-audit.zip"'})
