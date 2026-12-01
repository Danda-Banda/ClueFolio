"""ClueFolio extraction and evidence-gathering pipeline.

The pipeline deliberately distinguishes metadata verification from factual verification.
No external search result is treated as proof that a claim is true.
"""
from __future__ import annotations

import hashlib
from html.parser import HTMLParser
import io
import ipaddress
import mimetypes
import json
import re
import socket
import unicodedata
from difflib import SequenceMatcher
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path
from urllib.parse import urlparse
from typing import Any

import fitz
import requests
import urllib3
from PIL import Image, ExifTags, ImageOps
from pptx import Presentation

try:
    import pytesseract
except Exception:  # optional system dependency
    pytesseract = None

TIMEOUT = 8
MAX_EXTERNAL_LOOKUPS = 6
MAX_URL_CHECKS = 8
MAX_DOI_CHECKS = 8
MAX_DOCUMENT_PAGES = 500
MAX_IMAGE_PIXELS = 25_000_000
MAX_PDF_OCR_PIXELS = 20_000_000
HEADERS = {"User-Agent": "ClueFolio/1.3.1 (open-source presentation audit; contact: project maintainer)"}
URL_RE = re.compile(r"https?://[^\s<>\])}]+", re.I)
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)
YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def average_hash(data: bytes) -> str | None:
    """Small perceptual hash for near-duplicate hints, not identity proof."""
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                return None
            image = source.convert("L").resize((8, 8), Image.Resampling.LANCZOS)
        pixels = list(image.tobytes())
        avg = sum(pixels) / len(pixels)
        return "".join("1" if px >= avg else "0" for px in pixels)
    except Exception:
        return None


def ocr_bytes(data: bytes) -> tuple[str, str]:
    if pytesseract is None:
        return "", "Tesseract Python wrapper is unavailable."
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > MAX_IMAGE_PIXELS:
                return "", f"Image exceeds the {MAX_IMAGE_PIXELS:,}-pixel OCR safety limit."
            img = source.convert("RGB")
        img.thumbnail((3500, 3500))
        try:
            text = pytesseract.image_to_string(img, lang="ces+eng").strip()
            return text, "Tesseract (ces+eng)"
        except Exception:
            text = pytesseract.image_to_string(img, lang="eng").strip()
            return text, "Tesseract (eng fallback)"
    except Exception as exc:
        return "", f"OCR failed: {str(exc)[:120]}"


def clean_url(url: str) -> str:
    return url.rstrip(".,;:!?\"'")


def text_items(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [re.sub(r"\s+", " ", part).strip() for part in parts if len(part.strip()) > 35]



def _shape_alt_text(shape) -> str:
    try:
        if shape.shape_type == 13:
            node = shape._element.nvPicPr.cNvPr
            value = node.get("descr", "") or ""
            if value.lower() in {"image.png", "image.jpeg", "image.jpg", "picture"}:
                return ""
            return value
    except Exception:
        pass
    return ""


def _shape_text_and_images(shapes, slide_no: int, images: list[dict], hyperlinks: list[dict], parts: list[str]):
    """Walk nested PowerPoint groups so grouped pictures/text are not silently missed."""
    for shape in shapes:
        if getattr(shape, "has_text_frame", False):
            value = shape.text.strip()
            if value:
                parts.append(value)
            try:
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        address = run.hyperlink.address
                        if address:
                            hyperlinks.append({"slide": slide_no, "url": address, "text": run.text[:250]})
            except Exception:
                pass
        if getattr(shape, "has_table", False):
            for row in shape.table.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        if getattr(shape, "shape_type", None) == 13:  # PICTURE
            try:
                blob = shape.image.blob
                ext = shape.image.ext or "bin"
                picture_url = ""
                try:
                    picture_url = shape.click_action.hyperlink.address or ""
                except Exception:
                    pass
                images.append({
                    "slide": slide_no,
                    "name": f"slide-{slide_no}-image-{len(images)+1}.{ext}",
                    "data": blob,
                    "sha256": sha256(blob),
                    "content_type": shape.image.content_type,
                    "alt_text": _shape_alt_text(shape),
                    "placement": "slide_shape",
                    "direct_hyperlink": picture_url or None,
                    "crop": {
                        "left": round(getattr(shape, "crop_left", 0), 4),
                        "right": round(getattr(shape, "crop_right", 0), 4),
                        "top": round(getattr(shape, "crop_top", 0), 4),
                        "bottom": round(getattr(shape, "crop_bottom", 0), 4),
                    },
                })
            except Exception:
                pass
        # Group shapes expose .shapes; avoid recursing into unrelated objects.
        if getattr(shape, "shape_type", None) == 6 and hasattr(shape, "shapes"):
            _shape_text_and_images(shape.shapes, slide_no, images, hyperlinks, parts)


def extract_pptx(data: bytes):
    prs = Presentation(io.BytesIO(data))
    if len(prs.slides) > MAX_DOCUMENT_PAGES:
        raise ValueError(f"Prezentace překračuje limit {MAX_DOCUMENT_PAGES} snímků.")
    slides, images, hyperlinks = [], [], []
    for i, slide in enumerate(prs.slides, 1):
        parts: list[str] = []
        _shape_text_and_images(slide.shapes, i, images, hyperlinks, parts)
        # Slide-level linked objects can be present without text runs.
        try:
            for rel in slide.part.rels.values():
                if "hyperlink" in rel.reltype and rel.target_ref:
                    hyperlinks.append({"slide": i, "url": rel.target_ref, "text": "PowerPoint hyperlink"})
        except Exception:
            pass
        notes = ""
        try:
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
        except Exception:
            pass
        slides.append({"slide": i, "text": "\n".join(parts), "notes": notes, "ocr_text": ""})
    # Also list raster assets stored in the PPTX package that are not exposed as
    # ordinary picture shapes (for example some master/background/chart assets).
    # Their exact slide placement may not be recoverable from the package alone.
    known_hashes = {item["sha256"] for item in images}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            for member in package.namelist():
                if not member.startswith("ppt/media/") or member.endswith("/"):
                    continue
                blob = package.read(member)
                digest = sha256(blob)
                if digest in known_hashes:
                    continue
                try:
                    with Image.open(io.BytesIO(blob)) as asset:
                        asset.verify()
                        ext = (asset.format or Path(member).suffix.lstrip(".") or "bin").lower()
                except Exception:
                    continue
                content_type = mimetypes.guess_type(member)[0] or f"image/{ext}"
                images.append({"slide": None, "name": Path(member).name, "data": blob,
                               "sha256": digest, "content_type": content_type, "alt_text": "",
                               "crop": None, "placement": "unmapped_package_asset"})
                known_hashes.add(digest)
    except Exception:
        pass
    return slides, images, hyperlinks


def extract_pdf(data: bytes):
    doc = fitz.open(stream=data, filetype="pdf")
    if doc.page_count > MAX_DOCUMENT_PAGES:
        doc.close()
        raise ValueError(f"PDF překračuje limit {MAX_DOCUMENT_PAGES} stran.")
    slides, images, hyperlinks = [], [], []
    seen_per_page: set[tuple[int, int]] = set()
    for i, page in enumerate(doc, 1):
        text = page.get_text("text") or ""
        ocr_text, ocr_status = "", "Not needed"
        if not text.strip():
            page_rect = page.rect
            page_area = max(1.0, page_rect.width * page_rect.height)
            scale = min(1.6, (MAX_PDF_OCR_PIXELS / page_area) ** 0.5)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            ocr_text, ocr_status = ocr_bytes(pix.tobytes("png"))
        slides.append({"slide": i, "text": text, "notes": "", "ocr_text": ocr_text, "ocr_status": ocr_status})
        try:
            for link in page.get_links():
                uri = link.get("uri")
                if uri:
                    hyperlinks.append({"slide": i, "url": uri, "text": "PDF hyperlink"})
        except Exception:
            pass
        for item in page.get_images(full=True):
            xref = item[0]
            key = (i, xref)
            if key in seen_per_page:
                continue
            seen_per_page.add(key)
            try:
                extracted = doc.extract_image(xref)
                blob = extracted["image"]
                ext = extracted.get("ext", "bin")
                images.append({"slide": i, "name": f"page-{i}-image-{len(images)+1}.{ext}", "data": blob,
                               "sha256": sha256(blob), "content_type": f"image/{ext}", "alt_text": "", "crop": None})
            except Exception:
                pass
    return slides, images, hyperlinks


def _public_host(host: str, port: int) -> tuple[bool, str, list[str]]:
    """Resolve once and return only globally routable addresses for a pinned connection."""
    if host.lower().rstrip(".") == "localhost" or host.lower().endswith((".localhost", ".local")):
        return False, "Lokální hostname je blokován.", []
    try:
        try:
            literal = ipaddress.ip_address(host)
            addresses = [str(literal)]
        except ValueError:
            addresses = sorted({entry[4][0].split("%", 1)[0]
                                for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
        if not addresses or any(not ipaddress.ip_address(addr).is_global for addr in addresses):
            return False, "URL směřuje na neveřejnou nebo rezervovanou IP adresu.", []
        return True, "", addresses
    except Exception:
        # Fail closed: DNS and address parsing failures must never trigger a request.
        return False, "DNS lookup selhal nebo hostname nelze bezpečně ověřit.", []


def verify_url(url: str) -> dict:
    """Check reachability while pinning the TCP connection to the validated DNS result.

    The original hostname remains in the Host header and, for HTTPS, in SNI and
    certificate hostname verification. Redirects are deliberately not followed.
    """
    response = None
    pool = None
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return {"url": url, "status": "invalid", "detail": "Neplatný nebo nepovolený HTTP(S) odkaz."}
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if port not in (80, 443):
            return {"url": url, "status": "blocked", "detail": "Nestandardní port je blokován."}
        allowed, reason, addresses = _public_host(parsed.hostname, port)
        if not allowed:
            return {"url": url, "status": "blocked", "detail": reason}

        # Never pass the hostname to a second resolver during connect(). Pin the
        # socket destination to the exact public IP validated above.
        target_ip = addresses[0]
        request_target = parsed.path or "/"
        if parsed.query:
            request_target += "?" + parsed.query
        host_header = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        default_port = 443 if parsed.scheme == "https" else 80
        if port != default_port:
            host_header += f":{port}"
        headers = {**HEADERS, "Host": host_header, "Connection": "close"}
        if parsed.scheme == "https":
            pool = urllib3.HTTPSConnectionPool(
                host=target_ip, port=port, timeout=TIMEOUT, maxsize=1,
                retries=False, cert_reqs="CERT_REQUIRED",
                server_hostname=parsed.hostname, assert_hostname=parsed.hostname,
            )
        else:
            pool = urllib3.HTTPConnectionPool(
                host=target_ip, port=port, timeout=TIMEOUT, maxsize=1, retries=False,
            )
        response = pool.request("GET", request_target, headers=headers,
                                redirect=False, preload_content=False)
        code, location = response.status, response.headers.get("Location")
        if 200 <= code < 300:
            status, detail = "reachable", "Server vrátil úspěšný HTTP status. Obsah a pravdivost zdroje tím nejsou ověřeny."
        elif 300 <= code < 400:
            status, detail = "redirect", "Odkaz přesměrovává; cílová adresa nebyla automaticky otevřena."
        else:
            status, detail = "http_error", f"Server vrátil HTTP {code}."
        return {"url": url, "status": status, "http_status": code,
                "redirect_target": location, "detail": detail}
    except Exception:
        return {"url": url, "status": "unreachable", "detail": "Cílový server neodpovídá nebo nelze bezpečně navázat spojení."}
    finally:
        if response is not None:
            response.close()
        if pool is not None:
            pool.close()


def crossref_lookup(doi: str) -> dict:
    doi = doi.rstrip(".,;:)")
    try:
        response = requests.get("https://api.crossref.org/works/" + requests.utils.quote(doi, safe=""),
                                headers=HEADERS, timeout=TIMEOUT)
        if response.status_code != 200:
            return {"doi": doi, "status": "not_found", "detail": "Crossref pro toto DOI nevrátil záznam."}
        message = response.json().get("message", {})
        authors = [((a.get("family", "") + ", " + a.get("given", "")).strip(", ")) for a in message.get("author", [])[:10]]
        title = (message.get("title") or [""])[0]
        date_parts = ((message.get("published-print") or message.get("published-online") or message.get("created") or {}).get("date-parts") or [[None]])[0]
        year = date_parts[0] if date_parts else None
        return {"doi": doi, "status": "found", "title": title, "authors": authors, "year": year,
                "container": (message.get("container-title") or [""])[0], "publisher": message.get("publisher"),
                "url": message.get("URL"), "type": message.get("type"), "volume": message.get("volume"),
                "issue": message.get("issue"), "page": message.get("page"),
                "metadata_source": "Crossref", "verification_note": "Potvrzuje existenci metadatového záznamu, nikoliv podporu tvrzení."}
    except Exception as exc:
        return {"doi": doi, "status": "lookup_error", "detail": str(exc)[:160]}


def search_openalex(query: str, limit: int = 3) -> list[dict]:
    if len(query.strip()) < 12:
        return []
    try:
        response = requests.get("https://api.openalex.org/works", params={"search": query[:240], "per-page": limit},
                                headers=HEADERS, timeout=TIMEOUT)
        if response.status_code != 200:
            return []
        results = []
        for work in response.json().get("results", []):
            results.append({"title": work.get("title"), "year": work.get("publication_year"),
                            "doi": work.get("doi"), "url": (work.get("primary_location") or {}).get("landing_page_url"),
                            "cited_by_count": work.get("cited_by_count"), "source": "OpenAlex",
                            "relevance_note": "Kandidátní odborná publikace; relevanci a podporu tvrzení je nutné ověřit v plném textu."})
        return results
    except Exception:
        return []


class _SearchResultsParser(HTMLParser):
    """Minimal parser for DuckDuckGo's public HTML result page."""
    def __init__(self):
        super().__init__()
        self.results = []
        self.current = None
        self.capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())
        if tag == "a" and "result__a" in classes:
            self.current = {"title": "", "url": attrs.get("href", ""), "snippet": ""}
            self.capture = "title"
        elif self.current and "result__snippet" in classes:
            self.capture = "snippet"

    def handle_data(self, data):
        if self.current and self.capture in ("title", "snippet"):
            self.current[self.capture] += data

    def handle_endtag(self, tag):
        if self.current and self.capture == "title" and tag == "a":
            self.capture = None
        elif self.current and self.capture == "snippet" and tag in ("a", "div", "td"):
            self.capture = None
            if self.current.get("title") and self.current.get("url"):
                self.results.append(self.current)
                self.current = None


def search_public_web(query: str, limit: int = 4) -> list[dict]:
    """Find public-web leads. These are candidates, not verified source matches."""
    query = re.sub(r"\s+", " ", query).strip()
    if len(query) < 18:
        return []
    try:
        output = []
        # Exact phrase is more precise; if it yields no results, broaden the query.
        for search_query in ('"' + query[:180] + '"', query[:180]):
            response = requests.get(
                "https://html.duckduckgo.com/html/",
                params={"q": search_query}, headers=HEADERS, timeout=TIMEOUT,
            )
            if response.status_code != 200:
                continue
            parser = _SearchResultsParser()
            parser.feed(response.text)
            for hit in parser.results:
                url = hit.get("url", "")
                parsed = urlparse(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue
                if any(existing["url"] == url for existing in output):
                    continue
                title = re.sub(r"\s+", " ", hit.get("title", "")).strip()
                snippet = re.sub(r"\s+", " ", hit.get("snippet", "")).strip()
                overlap = _similarity_percent(query, title + " " + snippet)
                output.append({
                    "title": title[:240], "url": url, "snippet": snippet[:600],
                    "source": "DuckDuckGo – veřejné webové vyhledávání",
                    "query_overlap_percent": overlap,
                    "match_type": "Překryv obsahových slov dotazu s titulkem a krátkým úryvkem výsledku",
                    "relevance_note": "Kandidát nalezený veřejným vyhledáváním. Překryv se počítá pouze z titulku a krátkého úryvku výsledku; nejde o porovnání s celou webovou stránkou, procento plagiátorství ani důkaz převzetí."
                })
                if len(output) >= limit:
                    break
            if output:
                break
        output.sort(key=lambda item: item.get("query_overlap_percent", 0), reverse=True)
        return output[:limit]
    except Exception:
        return []


def search_crossref(query: str, limit: int = 3) -> list[dict]:
    """Search Crossref bibliographic metadata for a claim/citation candidate."""
    if len(query.strip()) < 18:
        return []
    try:
        response = requests.get(
            "https://api.crossref.org/works",
            params={"query.bibliographic": query[:240], "rows": limit},
            headers=HEADERS, timeout=TIMEOUT,
        )
        if response.status_code != 200:
            return []
        results = []
        for item in response.json().get("message", {}).get("items", []):
            date_parts = ((item.get("published-print") or item.get("published-online") or {}).get("date-parts") or [[None]])[0]
            doi = item.get("DOI")
            title = (item.get("title") or [""])[0]
            authors = [", ".join(x for x in (a.get("family"), a.get("given")) if x) for a in item.get("author", [])[:5]]
            year = date_parts[0] if date_parts else None
            overlap = _similarity_percent(query, " ".join([title, *authors, str(year or "")]))
            results.append({
                "title": title, "authors": authors, "year": year, "doi": doi,
                "url": item.get("URL") or ("https://doi.org/" + doi if doi else None),
                "source": "Crossref", "query_overlap_percent": overlap,
                "match_type": "Překryv textu citace/tvrzení s bibliografickými metadaty",
                "relevance_note": "Bibliografický kandidát vyhledaný podle textu. Překryv metadat není důkazem, že publikace tvrzení podporuje; ověř původní dokument."
            })
        results.sort(key=lambda item: item.get("query_overlap_percent", 0), reverse=True)
        return results
    except Exception:
        return []


def iso690(item: dict) -> str:
    """Practical ISO 690-style web bibliography draft; not a certified standard engine."""
    authors = item.get("authors") or []
    author = "; ".join(authors) if authors else "NEZNÁMÝ AUTOR"
    title = item.get("title") or "Název nezjištěn"
    bits = [author + ".", title + "."]
    if item.get("container"):
        bits.append(item["container"] + ".")
    if item.get("volume"):
        bits.append("Roč. " + str(item["volume"]) + ".")
    if item.get("issue"):
        bits.append("Č. " + str(item["issue"]) + ".")
    if item.get("page"):
        bits.append("S. " + str(item["page"]) + ".")
    if item.get("publisher"):
        bits.append(item["publisher"] + ".")
    if item.get("year"):
        bits.append(str(item["year"]) + ".")
    if item.get("doi"):
        bits.append("Dostupné z: https://doi.org/" + item["doi"].removeprefix("https://doi.org/") + ".")
    elif item.get("url"):
        bits.append("Dostupné z: " + item["url"] + ".")
    bits.append(f"[cit. {date.today().isoformat()}]")
    return " ".join(bits)


def _image_metadata(blob: bytes) -> dict:
    result: dict[str, Any] = {"dimensions": None, "format": None, "exif": {}, "perceptual_hash": average_hash(blob)}
    try:
        with Image.open(io.BytesIO(blob)) as image:
            result["dimensions"] = list(image.size)
            result["format"] = image.format
            if image.width * image.height > MAX_IMAGE_PIXELS:
                result["exif_note"] = f"Metadata decoding skipped above {MAX_IMAGE_PIXELS:,} pixels."
                return result
            exif = image.getexif()
            for tag, value in list(exif.items())[:30]:
                name = ExifTags.TAGS.get(tag, str(tag))
                if isinstance(value, bytes):
                    value = value[:120].decode("utf-8", "replace")
                result["exif"][name] = str(value)[:300]
    except Exception:
        pass
    return result



def _content_tokens(text: str) -> set[str]:
    """Normalize text for conservative within-document similarity checks."""
    normalized = unicodedata.normalize("NFKD", text.lower())
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    tokens = re.findall(r"[a-z0-9]{3,}", normalized)
    stop = {"the", "and", "for", "that", "with", "from", "this", "are", "was", "were", "have", "has", "into", "their", "they", "you", "your", "jak", "ktera", "ktery", "ktere", "jako", "nebo", "proto", "protoze", "tedy", "jsou", "bylo", "byla", "byli", "tento", "tato", "toto", "jeho", "jejich", "takze", "kdyz", "kde", "kdy", "ale", "jsem", "jsme", "jste", "jste", "se", "pro", "pri", "nad", "pod", "bez", "mezi", "dalsi", "vice", "mene"}
    return {token for token in tokens if token not in stop}


def _similarity_percent(left: str, right: str) -> float:
    """Token Jaccard overlap, intended only as an internal duplicate hint."""
    a, b = _content_tokens(left), _content_tokens(right)
    if not a or not b:
        return 0.0
    return round(100 * len(a & b) / len(a | b), 1)


def _internal_similarity(slides: list[dict]) -> dict:
    """Compare slide text only with other slides in the same uploaded file."""
    rows = []
    for slide in slides:
        text = "\n".join((slide.get("text", ""), slide.get("notes", ""), slide.get("ocr_text", ""))).strip()
        rows.append((slide.get("slide"), text))
    pairs = []
    for index, (slide_a, text_a) in enumerate(rows):
        if len(_content_tokens(text_a)) < 8:
            continue
        for slide_b, text_b in rows[index + 1:]:
            if len(_content_tokens(text_b)) < 8:
                continue
            score = _similarity_percent(text_a, text_b)
            if score >= 25:
                pairs.append({"slide_a": slide_a, "slide_b": slide_b, "overlap_percent": score,
                              "method": "Jaccardův překryv normalizovaných slov",
                              "note": "Porovnání pouze mezi snímky této prezentace. Nejde o kontrolu proti internetu ani databázi cizích prací."})
    pairs.sort(key=lambda item: item["overlap_percent"], reverse=True)

    sentence_map: dict[str, dict] = {}
    for slide_no, text in rows:
        for sentence in text_items(text):
            tokens = _content_tokens(sentence)
            if len(tokens) < 7:
                continue
            key = " ".join(sorted(tokens))
            sentence_map.setdefault(key, {"sentence": sentence[:500], "slides": []})["slides"].append(slide_no)
    repeated = [item for item in sentence_map.values() if len(set(item["slides"])) > 1]
    for item in repeated:
        item["slides"] = sorted(set(item["slides"]))
    return {"pairs": pairs, "repeated_sentences": repeated,
            "method": "Jaccardův překryv množin obsahových slov po normalizaci; shody jsou pouze signál k ruční kontrole."}


def _claim_candidates(slides: list[dict]) -> list[dict]:
    claims = []
    seen = set()
    for slide in slides:
        sources = (("text", slide.get("text", "")), ("speaker_notes", slide.get("notes", "")),
                   ("ocr", slide.get("ocr_text", "")))
        for source_part, text in sources:
            for sentence in text_items(text):
                normalized = re.sub(r"\W+", " ", sentence.lower()).strip()
                if normalized in seen or len(sentence.split()) < 7 or re.search(r"\b(zdroj|source|http|doi:|bibliografie|literatura|references)\b", sentence, re.I):
                    continue
                seen.add(normalized)
                claims.append({"slide": slide["slide"], "source_part": source_part, "claim": sentence,
                               "status": "needs_review", "search_query": sentence[:220], "evidence": [],
                               "verification_note": "Automatické vyhledání kandidátních zdrojů není potvrzení pravdivosti."})
    return claims[:40]


def analyse(filename: str, data: bytes, perform_network: bool = True) -> tuple[dict, list[dict]]:
    ext = Path(filename).suffix.lower()
    if ext == ".pptx":
        slides, images, hyperlinks = extract_pptx(data)
    elif ext == ".pdf":
        slides, images, hyperlinks = extract_pdf(data)
    else:
        raise ValueError("Podporujeme pouze PPTX a PDF.")

    image_ocr_status = {}
    image_text_by_slide: dict[int, list[str]] = {}
    for image in images:
        extracted_text, status = ocr_bytes(image["data"])
        image["ocr_text"] = extracted_text
        image_ocr_status[image["name"]] = status
        if extracted_text:
            image_text_by_slide.setdefault(image["slide"], []).append(extracted_text)
    for slide in slides:
        combined = slide.get("ocr_text", "")
        if image_text_by_slide.get(slide["slide"]):
            combined = (combined + "\n" + "\n".join(image_text_by_slide[slide["slide"]])).strip()
        slide["ocr_text"] = combined

    all_text = "\n".join("\n".join((s.get("text", ""), s.get("notes", ""), s.get("ocr_text", ""))) for s in slides)
    all_urls = [clean_url(u) for u in URL_RE.findall(all_text)] + [clean_url(h["url"]) for h in hyperlinks]
    urls = sorted(set(u for u in all_urls if u))
    dois = sorted(set(match.rstrip(".,;:)") for match in DOI_RE.findall(all_text)))
    url_checks = []
    doi_checks = []
    claims = _claim_candidates(slides)
    if perform_network:
        for claim in claims:
            claim["source_search_performed"] = False
        jobs = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            for index, url in enumerate(urls[:MAX_URL_CHECKS]):
                jobs[pool.submit(verify_url, url)] = ("url", index)
            for index, doi in enumerate(dois[:MAX_DOI_CHECKS]):
                jobs[pool.submit(crossref_lookup, doi)] = ("doi", index)
            for index, claim in enumerate(claims[:MAX_EXTERNAL_LOOKUPS]):
                claim["source_search_performed"] = True
                jobs[pool.submit(search_openalex, claim["search_query"], 2)] = ("claim_openalex", index)
                jobs[pool.submit(search_crossref, claim["search_query"], 2)] = ("claim_crossref", index)
                jobs[pool.submit(search_public_web, claim["search_query"], 3)] = ("claim_web", index)
            for future in as_completed(jobs):
                kind, index = jobs[future]
                try:
                    result = future.result()
                except Exception:
                    result = [] if kind.startswith("claim_") else {"status": "lookup_error"}
                if kind == "url": url_checks.append(result)
                elif kind == "doi": doi_checks.append(result)
                elif kind == "claim_openalex": claims[index]["evidence"] = result
                elif kind == "claim_crossref": claims[index]["bibliographic_candidates"] = result
                elif kind == "claim_web": claims[index]["web_matches"] = result
        url_checks.sort(key=lambda item: urls.index(item["url"]))
        doi_checks.sort(key=lambda item: dois.index(item["doi"]))
    else:
        for claim in claims:
            claim["source_search_performed"] = False
        url_checks = [{"url": url, "status": "not_checked", "detail": "Síťová kontrola byla vypnuta."} for url in urls[:MAX_URL_CHECKS]]
        doi_checks = [{"doi": doi, "status": "not_checked"} for doi in dois[:MAX_DOI_CHECKS]]
    for url in urls[MAX_URL_CHECKS:]:
        url_checks.append({"url": url, "status": "not_checked", "detail": "Limit rychlé kontroly cloudu; odkaz je extrahován, ale nebyl síťově prověřen."})
    for doi in dois[MAX_DOI_CHECKS:]:
        doi_checks.append({"doi": doi, "status": "not_checked", "detail": "Limit rychlé kontroly cloudu; DOI je extrahováno, ale nebylo ověřeno přes Crossref."})

    citation_candidates = []
    for slide in slides:
        citation_text = "\n".join((slide.get("text", ""), slide.get("notes", ""), slide.get("ocr_text", "")))
        for line in citation_text.splitlines():
            if YEAR_RE.search(line) and (re.search(r"\(|\[|,", line)) and len(line.strip()) > 8:
                citation_candidates.append({"slide": slide["slide"], "text": line.strip()[:500],
                                            "status": "needs_manual_resolution",
                                            "note": "Autor–rok citace rozpoznána heuristicky; bibliografický záznam nebyl jednoznačně spárován."})

    if perform_network:
        citation_jobs = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for index, citation in enumerate(citation_candidates[:8]):
                citation_jobs[pool.submit(search_crossref, citation["text"], 3)] = index
            for future in as_completed(citation_jobs):
                index = citation_jobs[future]
                try:
                    citation_candidates[index]["bibliographic_matches"] = future.result()
                except Exception:
                    citation_candidates[index]["bibliographic_matches"] = []
    else:
        for citation in citation_candidates:
            citation["bibliographic_matches"] = []

    # Match references found on a slide to claims on that slide. This is a lead,
    # not proof that the URL is the original source of the claim or image.
    links_by_slide: dict[int, list[str]] = {}
    for link in hyperlinks:
        slide_no, url = link.get("slide"), link.get("url")
        if slide_no and url and url.startswith(("http://", "https://")):
            links_by_slide.setdefault(slide_no, []).append(url)
    dois_by_slide: dict[int, list[str]] = {}
    for slide in slides:
        slide_text = "\n".join((slide.get("text", ""), slide.get("notes", ""), slide.get("ocr_text", "")))
        dois_by_slide[slide["slide"]] = sorted(set(x.rstrip(".,;:)") for x in DOI_RE.findall(slide_text)))
    for claim in claims:
        slide_no = claim.get("slide")
        claim["slide_source_references"] = (
            [{"type": "URL", "url": url, "relation": "Odkaz nalezený na stejném snímku; souvislost je nutné ověřit."} for url in links_by_slide.get(slide_no, [])]
            + [{"type": "DOI", "doi": doi, "url": "https://doi.org/" + doi, "relation": "DOI nalezené na stejném snímku; souvislost je nutné ověřit."} for doi in dois_by_slide.get(slide_no, [])]
        )
        claim.setdefault("bibliographic_candidates", [])
        claim.setdefault("web_matches", [])

    # Search text embedded in/attached to images as a source lead. This is not
    # reverse-image search: it can only find pages containing similar wording.
    image_text_candidates: dict[str, list[dict]] = {}
    if perform_network:
        image_jobs = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for image in images:
                query = " ".join((image.get("alt_text", ""), image.get("ocr_text", ""))).strip()
                if len(query) >= 24 and len(image_jobs) < 5:
                    image_jobs[pool.submit(search_public_web, query[:220], 3)] = image["name"]
            for future in as_completed(image_jobs):
                try:
                    image_text_candidates[image_jobs[future]] = future.result()
                except Exception:
                    image_text_candidates[image_jobs[future]] = []

    exact_hashes: dict[str, int] = {}
    for image in images:
        exact_hashes[image["sha256"]] = exact_hashes.get(image["sha256"], 0) + 1
    near_duplicates: dict[str, list[str]] = {image["name"]: [] for image in images}
    for index, first in enumerate(images):
        hash_a = average_hash(first["data"])
        if not hash_a:
            continue
        for second in images[index + 1:]:
            hash_b = average_hash(second["data"])
            if hash_b and len(hash_a) == len(hash_b) and sum(a != b for a, b in zip(hash_a, hash_b)) <= 8:
                near_duplicates[first["name"]].append(second["name"])
                near_duplicates[second["name"]].append(first["name"])

    image_rows = []
    for image in images:
        metadata = _image_metadata(image["data"])
        slide_no = image.get("slide")
        slide_links = links_by_slide.get(slide_no, []) if slide_no else []
        direct_link = image.get("direct_hyperlink")
        candidates = []
        if direct_link:
            candidates.append({"url": direct_link, "relation": "Přímý hyperlink připojený k obrázku v PowerPointu", "strength": "direct_link"})
        for link in slide_links:
            if link != direct_link:
                candidates.append({"url": link, "relation": "Odkaz na stejném snímku; může souviset s obrázkem, ale původ nepotvrzuje", "strength": "same_slide"})
        image_rows.append({k: v for k, v in image.items() if k != "data"} | metadata | {
            "duplicate_count": exact_hashes[image["sha256"]],
            "near_duplicate_images": near_duplicates.get(image["name"], []),
            "text_search_candidates": image_text_candidates.get(image["name"], []),
            "source_candidates": candidates,
            "search_links": {"google_lens": "https://lens.google.com/upload", "tineye": "https://tineye.com/",
                             "bing_visual": "https://www.bing.com/visualsearch"},
            "provenance_status": "direct_link_found" if direct_link else ("slide_links_found" if candidates else "no_source_link_found"),
            "provenance_note": ("Obrázek obsahuje přímý hyperlink. Ověř, zda vede na původní zdroj." if direct_link else
                                "Na stejném snímku jsou odkazy, které mohou souviset s obrázkem; jejich vztah není prokázán." if candidates else
                                "V souboru nebyl nalezen přímý zdrojový odkaz. Použij vizuální vyhledávání; hash a EXIF samy původ neurčují.")
        })

    bibliography = [iso690(item) for item in doi_checks if item.get("status") == "found"]
    internal_similarity = _internal_similarity(slides)
    summary = {"slide_count": len(slides), "image_count": len(images), "url_count": len(urls),
               "doi_count": len(dois), "claim_count": len(claims), "citation_candidate_count": len(citation_candidates),
               "image_ocr_count": sum(bool(image.get("ocr_text")) for image in images),
               "url_checked_count": min(len(urls), MAX_URL_CHECKS), "doi_checked_count": min(len(dois), MAX_DOI_CHECKS),
               "claim_source_search_count": min(len(claims), MAX_EXTERNAL_LOOKUPS),
               "claims_with_web_matches": sum(bool(item.get("web_matches")) for item in claims),
               "images_with_source_candidates": sum(bool(item.get("source_candidates")) for item in image_rows),
               "images_with_text_candidates": sum(bool(item.get("text_search_candidates")) for item in image_rows),
               "near_duplicate_image_pairs": sum(len(v) for v in near_duplicates.values()) // 2,
               "internal_similarity_pair_count": len(internal_similarity["pairs"]),
               "repeated_sentence_count": len(internal_similarity["repeated_sentences"]),
               "max_internal_similarity": max((item["overlap_percent"] for item in internal_similarity["pairs"]), default=0)}
    report = {
        "app": "ClueFolio", "version": "1.3.1", "filename": Path(filename).name,
        "file_sha256": sha256(data), "generated_at": date.today().isoformat(),
        "summary": summary, "slides": slides, "internal_similarity": internal_similarity, "images": image_rows, "urls": url_checks,
        "hyperlinks": hyperlinks, "dois": doi_checks, "claims": claims,
        "citation_candidates": citation_candidates, "bibliography": bibliography,
        "ocr_status": "available" if pytesseract is not None else "unavailable",
        "limitations": [
            "ClueFolio je nástroj pro sběr důkazů a kontrolu metadat, nikoli automatický certifikát pravdivosti.",
            "Přímý hyperlink připojený k obrázku je dohledatelná stopa, nikoli automaticky ověřený původ. Odkazy na stejném snímku jsou pouze kontextové kandidáty. Textové hledání používá pouze OCR/alternativní text, nikoli vizuální obsah. Google Lens a TinEye vyžadují ruční nahrání obrázku.",
            "OpenAlex, Crossref a veřejné webové vyhledávání vracejí kandidátní zdroje. Bez otevření původního zdroje a kontroly kontextu nelze tvrdit, že podporuje konkrétní tvrzení.",
            "Crossref potvrzuje existenci bibliografických metadat DOI, nikoli správnost citace v kontextu prezentace.",
            "Bibliografie je pracovní formátovací návrh inspirovaný ČSN ISO 690. Před odevzdáním ověř aktuální požadavky školy a úplnost údajů.",
            "U PDF jsou obrázky extrahovány jako samostatné objekty; některé vektorové ilustrace, pozadí nebo kompozitní prvky mohou vyžadovat render stránky.",
            "OCR vyžaduje nainstalovaný systémový Tesseract a jazykové balíčky. Bez nich se extrakce textu z rastrových obrázků přeskočí.",
            "Vnitřní procento podobnosti porovnává pouze text mezi snímky stejného souboru pomocí Jaccardova překryvu slov. Není to procento plagiátorství ani shoda s internetem či školní databází.",
            "Kvůli limitům bezplatného cloud hostingu se v jednom běhu síťově kontroluje nejvýše 8 URL, 8 DOI a vyhledávají se zdroje nejvýše pro 6 tvrzení. Všechny nalezené položky zůstávají v reportu; neprověřené jsou výslovně označené."
        ]
    }
    return report, images
