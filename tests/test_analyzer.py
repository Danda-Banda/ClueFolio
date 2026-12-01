import io
from unittest.mock import patch

from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from app.analyzer import analyse, average_hash, iso690, sha256, text_items, verify_url
from app.main import validate_upload


def make_png():
    image = Image.new('RGB', (32, 24), 'white')
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return buffer.getvalue()


def make_pptx():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1))
    box.text = 'The sample finding is that the Earth revolves around the Sun every year.'
    image = slide.shapes.add_picture(io.BytesIO(make_png()), Inches(1), Inches(2))
    image._element.nvPicPr.cNvPr.set('descr', 'Simple white test image')
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


def test_sha256():
    assert sha256(b'abc') == 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'


def test_text_items():
    assert text_items('This is a sufficiently long sentence for detection.')


def test_iso690():
    out = iso690({'authors': ['Novák, Jan'], 'title': 'Test', 'year': 2024, 'doi': '10.1234/test'})
    assert '10.1234/test' in out
    assert 'Novák, Jan' in out


def test_average_hash_is_deterministic():
    assert average_hash(make_png()) == average_hash(make_png())


def test_analyse_pptx_without_network_extracts_text_and_image():
    report, images = analyse('test.pptx', make_pptx(), perform_network=False)
    assert report['summary']['slide_count'] == 1
    assert report['summary']['image_count'] == 1
    assert 'Earth revolves' in report['slides'][0]['text']
    assert images[0]['data'].startswith(b'\x89PNG')
    assert report['images'][0]['sha256'] == sha256(images[0]['data'])
    assert report['images'][0]['alt_text'] == 'Simple white test image'


def test_analyse_reports_network_items_as_not_checked_when_disabled():
    report, _ = analyse('test.pptx', make_pptx(), perform_network=False)
    assert all(item['status'] == 'not_checked' for item in report['urls'] + report['dois'])


def test_validate_upload_rejects_fake_pdf():
    try:
        validate_upload('fake.pdf', b'not a pdf')
    except Exception as exc:
        assert getattr(exc, 'status_code', None) == 400
    else:
        raise AssertionError('Invalid PDF should be rejected')


def test_validate_upload_accepts_valid_pptx():
    validate_upload('test.pptx', make_pptx())


def test_localhost_url_is_blocked_before_request():
    result = verify_url('http://127.0.0.1/admin')
    assert result['status'] == 'blocked'



def test_api_upload_and_export(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main

    sample_report = {
        'app': 'ClueFolio', 'filename': 'sample.pptx', 'file_sha256': 'abc',
        'generated_at': '2026-11-27', 'summary': {'slide_count': 1, 'image_count': 0},
        'slides': [], 'images': [], 'urls': [], 'dois': [], 'claims': [],
        'citation_candidates': [], 'bibliography': [], 'limitations': []
    }
    monkeypatch.setattr(main, 'analyse', lambda name, data: (sample_report.copy(), []))
    client = TestClient(main.app)
    uploaded = client.post('/api/analyse', files={'file': ('sample.pptx', make_pptx(), 'application/vnd.openxmlformats-officedocument.presentationml.presentation')})
    assert uploaded.status_code == 200
    assert uploaded.json()['app'] == 'ClueFolio'
    exported = client.post('/api/export', json={'report': sample_report})
    assert exported.status_code == 200
    assert exported.headers['content-type'].startswith('application/zip')
    assert exported.content.startswith(b'PK')


def test_render_deployment_requires_auth_when_configured(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setenv('SLIDEPROOF_REQUIRE_AUTH', 'true')
    monkeypatch.delenv('SLIDEPROOF_USER', raising=False)
    monkeypatch.delenv('SLIDEPROOF_PASSWORD', raising=False)
    client = TestClient(app)
    assert client.get('/').status_code == 503
    assert client.get('/health').status_code == 200


def test_analyse_pdf_extracts_text_without_network():
    import fitz
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), 'A sufficiently long sentence about a documented research finding.')
    data = document.tobytes()
    document.close()
    report, images = analyse('test.pdf', data, perform_network=False)
    assert report['summary']['slide_count'] == 1
    assert 'documented research finding' in report['slides'][0]['text']
    assert images == []


def test_search_results_parser_extracts_title_url_and_snippet():
    from app.analyzer import _SearchResultsParser
    parser = _SearchResultsParser()
    parser.feed('''<div class="result"><a class="result__a" href="https://example.org/source">Example source</a><a class="result__snippet">A useful snippet about the subject.</a></div>''')
    assert parser.results == [{
        'title': 'Example source',
        'url': 'https://example.org/source',
        'snippet': 'A useful snippet about the subject.'
    }]


def test_analyse_offline_adds_image_provenance_fields_and_claim_reference_fields():
    report, _ = analyse('test.pptx', make_pptx(), perform_network=False)
    image = report['images'][0]
    assert image['provenance_status'] == 'no_source_link_found'
    assert image['source_candidates'] == []
    assert image['provenance_note']
    assert 'slide_source_references' in report['claims'][0]
    assert report['claims'][0]['web_matches'] == []
    assert report['claims'][0]['bibliographic_candidates'] == []


def test_powerpoint_picture_hyperlink_is_reported_as_direct_source_lead():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    picture = slide.shapes.add_picture(io.BytesIO(make_png()), Inches(1), Inches(1))
    picture.click_action.hyperlink.address = 'https://example.org/original-image'
    output = io.BytesIO()
    presentation.save(output)
    report, _ = analyse('linked.pptx', output.getvalue(), perform_network=False)
    image = report['images'][0]
    assert image['provenance_status'] == 'direct_link_found'
    assert image['source_candidates'][0]['url'] == 'https://example.org/original-image'


def test_internal_similarity_detects_repeated_content_between_slides():
    from app.analyzer import _internal_similarity
    slides = [
        {"slide": 1, "text": "The scientific method requires careful observation and repeated measurement of the same physical phenomenon."},
        {"slide": 2, "text": "The scientific method requires careful observation and repeated measurement of the same physical phenomenon."},
        {"slide": 3, "text": "Completely different content about cooking vegetables and preparing a simple dinner for friends."},
    ]
    result = _internal_similarity(slides)
    assert result["pairs"]
    assert result["pairs"][0]["slide_a"] == 1
    assert result["pairs"][0]["slide_b"] == 2
    assert result["pairs"][0]["overlap_percent"] == 100
    assert result["repeated_sentences"]


def test_report_contains_internal_similarity_and_version():
    report, _ = analyse('test.pptx', make_pptx(), perform_network=False)
    assert report['version'] == '1.3.1'
    assert 'internal_similarity' in report
    assert 'internal_similarity_pair_count' in report['summary']


def test_public_search_result_has_explicit_snippet_overlap(monkeypatch):
    from app.analyzer import search_public_web
    class Response:
        status_code = 200
        text = '<div class="result"><a class="result__a" href="https://example.org/a">Solar energy report</a><a class="result__snippet">Solar energy is converted into electricity by photovoltaic cells.</a></div>'
    monkeypatch.setattr('app.analyzer.requests.get', lambda *args, **kwargs: Response())
    results = search_public_web('Solar energy is converted into electricity by photovoltaic cells', 2)
    assert results
    assert results[0]['query_overlap_percent'] > 0
    assert 'short' in results[0]['relevance_note'] or 'úryvku' in results[0]['relevance_note']


def test_near_duplicate_image_detection_is_reported():
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    png = make_png()
    slide.shapes.add_picture(io.BytesIO(png), Inches(1), Inches(1))
    slide.shapes.add_picture(io.BytesIO(png), Inches(3), Inches(1))
    output = io.BytesIO()
    presentation.save(output)
    report, _ = analyse('duplicates.pptx', output.getvalue(), perform_network=False)
    assert report['summary']['near_duplicate_image_pairs'] == 1
    assert report['images'][0]['near_duplicate_images']


def test_dns_mixed_public_and_private_addresses_are_blocked(monkeypatch):
    import socket
    def fake_getaddrinfo(*args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 80)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 80)),
        ]
    monkeypatch.setattr('app.analyzer.socket.getaddrinfo', fake_getaddrinfo)
    result = verify_url('http://rebinding.example/resource')
    assert result['status'] == 'blocked'


def test_url_connection_is_pinned_to_validated_ip(monkeypatch):
    import socket
    import app.analyzer as analyzer
    captured = {}
    def fake_getaddrinfo(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]
    class FakeResponse:
        status = 200
        headers = {}
        def close(self): pass
    class FakePool:
        def __init__(self, host, port, **kwargs):
            captured['host'] = host
            captured['port'] = port
        def request(self, method, target, **kwargs):
            captured['method'] = method
            captured['target'] = target
            captured['headers'] = kwargs['headers']
            return FakeResponse()
        def close(self): pass
    monkeypatch.setattr(analyzer.socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(analyzer.urllib3, 'HTTPConnectionPool', FakePool)
    result = verify_url('http://example.org:80/source?q=1')
    assert result['status'] == 'reachable'
    assert captured['host'] == '93.184.216.34'
    assert captured['headers']['Host'] == 'example.org'
    assert captured['target'] == '/source?q=1'


def test_https_connection_uses_original_hostname_for_tls(monkeypatch):
    import socket
    import app.analyzer as analyzer
    captured = {}
    def fake_getaddrinfo(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]
    class FakeResponse:
        status = 302
        headers = {'Location': 'http://127.0.0.1/private'}
        def close(self): pass
    class FakePool:
        def __init__(self, host, port, **kwargs):
            captured.update(host=host, port=port, **kwargs)
        def request(self, method, target, **kwargs):
            captured['target'] = target
            return FakeResponse()
        def close(self): pass
    monkeypatch.setattr(analyzer.socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(analyzer.urllib3, 'HTTPSConnectionPool', FakePool)
    result = verify_url('https://example.org/a')
    assert result['status'] == 'redirect'
    assert captured['host'] == '93.184.216.34'
    assert captured['server_hostname'] == 'example.org'
    assert captured['assert_hostname'] == 'example.org'
    # Redirects are returned as evidence and are never followed.
    assert result['redirect_target'] == 'http://127.0.0.1/private'


def test_cluefolio_health_and_security_headers():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    response = client.get('/health')
    assert response.status_code == 200
    assert response.json()['app'] == 'ClueFolio'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['x-frame-options'] == 'DENY'


def test_export_rejects_legacy_or_forged_report_brand():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    response = client.post('/api/export', json={'report': {'app': 'SlideProof'}})
    assert response.status_code == 400


def test_static_ui_assets_are_served_with_cluefolio_brand():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    page = client.get('/')
    assert page.status_code == 200
    assert 'ClueFolio' in page.text
    assert 'SlideProof' not in page.text
    assert client.get('/static/app.js').status_code == 200
    assert client.get('/static/style.css').status_code == 200


def test_export_sanitizes_windows_path_in_image_filename():
    import io
    import zipfile
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    report = {
        'app': 'ClueFolio', 'filename': 'sample.pptx', 'summary': {},
        'images': [{'name': '..\\..\\secret.txt', 'download_data': 'data:text/plain;base64,aGVsbG8='}],
    }
    response = client.post('/api/export', json={'report': report})
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert 'images/001-secret.txt' in names
        assert not any('..' in name for name in names)


def test_cluefolio_auth_environment_variables_are_enforced(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setenv('CLUEFOLIO_REQUIRE_AUTH', 'true')
    monkeypatch.setenv('CLUEFOLIO_USER', 'test-user')
    monkeypatch.setenv('CLUEFOLIO_PASSWORD', 'test-password')
    client = TestClient(app)
    assert client.get('/').status_code == 401
    assert client.get('/', auth=('test-user', 'test-password')).status_code == 200


def test_oversized_raster_is_skipped_for_ocr_and_perceptual_hash():
    import io
    from PIL import Image
    from app.analyzer import average_hash, ocr_bytes
    image = Image.new('RGB', (5001, 5001), 'white')
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', optimize=True)
    payload = buffer.getvalue()
    assert average_hash(payload) is None
    text, status = ocr_bytes(payload)
    assert text == ''
    assert 'safety limit' in status
