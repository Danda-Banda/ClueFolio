# ClueFolio

Free, open-source presentation provenance and source-audit web app. Upload a `.pptx` or `.pdf` and extract slide text, speaker notes, images, OCR text (when Tesseract is installed), hyperlinks, URLs, DOI identifiers, citation-like lines, and candidate factual claims. It checks a bounded set of URLs and DOI records against public services, searches a small number of claims for candidate scholarly works, and exports an evidence report with extracted images.

ClueFolio is an evidence-gathering assistant, not a truth oracle, plagiarism verdict, or authenticity certificate.

## What ClueFolio can and cannot prove

- **Image provenance:** embedded raster images are extracted, hashed, previewed, and downloadable. Direct PowerPoint picture hyperlinks and links on the same slide are contextual leads; neither those links nor EXIF/hash data prove original authorship.
- **Reverse image search:** bulk Google Lens/TinEye searching is not available through a generally accessible free API. ClueFolio provides extracted files and direct links for manual visual search; it does not claim that every image was reverse-searched.
- **Citations:** DOI metadata is checked through Crossref. Author-year-looking citations are matched heuristically against bibliographic candidates. A candidate is not proof that it is the intended reference; check title, authors, year and source context.
- **Claim sourcing:** OpenAlex, Crossref and public web search return candidate sources for a bounded number of extracted claims. These are leads, not automatic fact checks. Inspect the original source and context.
- **Text similarity:** ClueFolio compares text only between slides in the same uploaded file. It does not compare the deck with the public web, school archives, books, or other students' submissions, and does not calculate an overall plagiarism percentage.
- **URL checks:** HTTP reachability is checked best-effort. A live website is not necessarily reliable, relevant, or truthful. Redirects are reported but never followed.
- **C2PA:** this release does not validate C2PA credentials or certify media provenance.

## Features

- PPTX: slide text, tables, speaker notes, linked text, embedded pictures, alt text and crop metadata.
- PDF: page text, hyperlinks, embedded images, and OCR fallback for scanned pages if Tesseract is available.
- OCR for extracted images when Tesseract and language packs are installed.
- Image dimensions, format, EXIF summary, SHA-256, average perceptual hash, exact duplicates, and near-duplicate hints.
- Text-based web-source leads for images using OCR/alt text when available; these are not visual reverse-image matches.
- URL reachability checks with DNS-pinned outbound connections, private/reserved IP rejection, strict port allow-list, and redirects disabled.
- DOI metadata via Crossref and bibliographic candidate matching for author–year citations.
- Per-claim candidate sources from Crossref, OpenAlex and public web search.
- ZIP export containing JSON, Markdown audit report, and extracted images.
- No database, user accounts, API keys, or paid services required for local use.

## Requirements

- Python 3.11–3.13 recommended.
- Tesseract OCR is optional and must be installed separately for OCR; install Czech (`ces`) and English (`eng`) language data for both languages.

## Run locally

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. On Windows, `start_windows.bat` can create the virtual environment, install dependencies, and start the server.

## Configuration and deployment

For a public deployment, configure HTTP Basic Authentication using environment variables:

- `CLUEFOLIO_USER`
- `CLUEFOLIO_PASSWORD` (use a long, unique random value)
- `CLUEFOLIO_REQUIRE_AUTH=true`

The included `render.yaml` is a Render Blueprint. Connect this repository in Render, select the available free instance if offered, and provide both secret environment variables when prompted. The `/health` endpoint stays public for health checks. The free instance may sleep and has constrained memory/request duration; provider plan limits can change. Do not deploy a public anonymous upload endpoint without rate limiting, abuse controls, monitoring, and a hardened outbound network policy.

Legacy `SLIDEPROOF_*` environment variables are accepted as fallback for existing deployments, but new deployments should use `CLUEFOLIO_*`.

## Privacy and security

- Uploaded documents are processed in memory and are not intentionally persisted by the application.
- For source discovery, selected text fragments (bounded claim sentences, citation lines, DOI strings, and OCR/alt text from a small number of images) may be sent to Crossref, OpenAlex, and/or a public search provider. The full presentation and extracted image files are not sent to those services for this search. Do not upload sensitive material unless you accept this processing.
- Upload size is limited to 25 MB; PPTX ZIP structure and uncompressed size are checked. Documents are limited to 500 slides/pages. OCR and perceptual hashing skip raster images above 25 million pixels; scanned PDF pages are rasterized with a 20-million-pixel ceiling.
- URL checks resolve hostnames once, reject the request if any resolved address is not globally routable, and pin the TCP connection to one of the validated public IPs. HTTPS certificate verification and SNI still use the original hostname. Redirects are not followed. This is defense-in-depth, not a substitute for an outbound firewall/proxy policy on a public service.
- Browser security headers and a restrictive Content Security Policy are enabled.
- HTTP Basic Auth is suitable as a basic access gate over HTTPS; it is not a substitute for stronger identity management, rate limiting, abuse prevention, or operational monitoring.
- The application has no durable job queue; very large documents or slow upstream services may exceed free-host request limits.

## Bounded cloud checks

To keep a free cloud instance responsive, a run checks at most 8 URLs, 8 DOI records, searches external services for a limited number of claims, and matches at most 8 author–year citation lines. Discovered items that are not checked are explicitly labelled in the report. Limits can be raised for local use after considering upstream rate limits and hosting resources.

## Tests

```bash
python -m compileall -q app
python -m pytest -q
node --check app/static/app.js
```

The test suite includes generated PPTX/PDF fixtures, upload validation, API upload/export, security headers, authentication configuration, and SSRF regression tests for mixed DNS answers, IP pinning, HTTPS hostname verification, and redirect handling.

## License

MIT. See [LICENSE](LICENSE).

## Release notes

### 1.3.1 — ClueFolio security and rebrand update

- Rebranded the application, reports, download archive, deployment blueprint, and environment configuration to ClueFolio.
- Fixed the DNS-rebinding SSRF weakness by pinning outbound URL checks to a validated public IP while preserving HTTPS hostname verification.
- Kept redirects disabled and added regression tests for mixed public/private DNS responses, IP pinning, HTTPS SNI/certificate hostname, and redirect behavior.
- Added a 500-page/slide processing cap, raster-image OCR/hash pixel limits, adaptive PDF OCR rasterization, and hardened exported image filenames against Windows-style path traversal.
- Updated documentation and deployment configuration; legacy `SLIDEPROOF_*` variables remain accepted as migration fallback.

### 1.3.0

- Adds text-based public-web source leads for images using OCR text and alternative text (not reverse-image search).
- Detects near-duplicate images inside the uploaded file using perceptual hashes.
- Broadens public-web search if exact-phrase search returns no results.

### 1.2.0

- Adds within-presentation slide similarity and repeated-sentence detection.
- Adds clearly labelled token-overlap scores for public search snippets and Crossref metadata.
- Includes similarity findings and more source candidates in the Markdown audit export.
- Keeps the distinction between candidate evidence and verified provenance.
