(() => {
  'use strict';
  let selectedFile = null;
  let report = null;
  let activeTab = 'overview';
  const $ = (id) => document.getElementById(id);
  const tabs = [...document.querySelectorAll('.nav-tab')];
  const dropzone = $('dropzone');

  $('choose').addEventListener('click', () => $('file').click());
  dropzone.addEventListener('click', (event) => {
    if (event.target.closest('button')) return;
    $('file').click();
  });
  dropzone.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); $('file').click(); }
  });
  $('file').addEventListener('change', () => selectFile($('file').files[0]));
  ['dragenter', 'dragover'].forEach(type => dropzone.addEventListener(type, event => {
    event.preventDefault(); dropzone.classList.add('is-dragging');
  }));
  ['dragleave', 'drop'].forEach(type => dropzone.addEventListener(type, event => {
    event.preventDefault(); dropzone.classList.remove('is-dragging');
  }));
  dropzone.addEventListener('drop', event => selectFile(event.dataTransfer.files[0]));
  $('dismiss-error').addEventListener('click', () => $('error').classList.add('hidden'));
  $('run').addEventListener('click', runAudit);
  $('export').addEventListener('click', exportReport);
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => setActiveTab(tab.dataset.tab));
    tab.addEventListener('keydown', event => {
      let next = null;
      if (event.key === 'ArrowDown' || event.key === 'ArrowRight') next = (index + 1) % tabs.length;
      if (event.key === 'ArrowUp' || event.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
      if (event.key === 'Home') next = 0;
      if (event.key === 'End') next = tabs.length - 1;
      if (next !== null) { event.preventDefault(); tabs[next].focus(); setActiveTab(tabs[next].dataset.tab); }
    });
  });

  function selectFile(file) {
    if (!file) return;
    const reject = message => {
      selectedFile = null;
      $('selected-file').classList.add('hidden');
      $('run').disabled = true;
      $('file').value = '';
      showError(message);
    };
    const extension = file.name.toLowerCase().split('.').pop();
    if (!['pptx', 'pdf'].includes(extension)) return reject('Vyberte soubor s příponou PPTX nebo PDF.');
    if (file.size > 25 * 1024 * 1024) return reject('Soubor je větší než povolených 25 MB.');
    if (!file.size) return reject('Vybraný soubor je prázdný.');
    selectedFile = file;
    $('file').value = '';
    $('selected-file').textContent = `${file.name} · ${formatBytes(file.size)}`;
    $('selected-file').classList.remove('hidden');
    $('drop-title').textContent = 'Soubor je připravený';
    $('run').disabled = false;
    $('error').classList.add('hidden');
  }

  async function runAudit() {
    if (!selectedFile) return;
    $('loading').classList.remove('hidden');
    $('loading').setAttribute('aria-busy', 'true');
    $('results').classList.add('hidden');
    $('error').classList.add('hidden');
    $('run').disabled = true;
    try {
      const form = new FormData();
      form.append('file', selectedFile);
      const response = await fetch('/api/analyse', { method: 'POST', body: form });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || 'Analýza selhala.');
      report = payload;
      renderReport();
      $('results').classList.remove('hidden');
      $('results').scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    } catch (error) {
      showError(error.message || 'Při analýze došlo k neznámé chybě.');
    } finally {
      $('loading').classList.add('hidden');
      $('loading').setAttribute('aria-busy', 'false');
      $('run').disabled = !selectedFile;
    }
  }

  async function exportReport() {
    if (!report) return;
    const button = $('export');
    button.disabled = true;
    try {
      const response = await fetch('/api/export', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ report })
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.detail || 'Export se nepodařil.');
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url; anchor.download = 'cluefolio-audit.zip';
      document.body.appendChild(anchor); anchor.click(); anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) { showError(error.message); }
    finally { button.disabled = false; }
  }

  function renderReport() {
    $('report-title').textContent = report.filename || 'Audit prezentace';
    $('report-sub').textContent = `SHA-256 ${report.file_sha256} · ${report.summary.slide_count} snímků · vytvořeno ${report.generated_at}`;
    const stats = [
      ['slide_count', 'Snímky'], ['image_count', 'Obrázky'], ['url_count', 'Odkazy'],
      ['doi_count', 'DOI'], ['claim_count', 'Tvrzení']
    ];
    $('stats').innerHTML = stats.map(([key, label]) => `<div class="stat"><strong>${Number(report.summary[key] || 0)}</strong><span>${label}</span></div>`).join('');
    $('image-count').textContent = report.summary.image_count || '';
    $('limits').innerHTML = (report.limitations || []).map(item => `<li>${escapeHtml(item)}</li>`).join('');
    setActiveTab('overview');
  }

  function setActiveTab(name) {
    activeTab = name;
    tabs.forEach(tab => {
      const active = tab.dataset.tab === name;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
    });
    $('panel').setAttribute('aria-labelledby', `tab-${name}`);
    renderPanel();
  }

  function renderPanel() {
    if (!report) return;
    const panel = $('panel');
    if (activeTab === 'overview') panel.innerHTML = overviewPanel();
    if (activeTab === 'slides') panel.innerHTML = slidesPanel();
    if (activeTab === 'images') panel.innerHTML = imagesPanel();
    if (activeTab === 'sources') panel.innerHTML = sourcesPanel();
    if (activeTab === 'claims') panel.innerHTML = claimsPanel();
    if (activeTab === 'similarity') panel.innerHTML = similarityPanel();
  }

  function overviewPanel() {
    const summary = report.summary;
    const broken = (report.urls || []).filter(item => ['http_error', 'unreachable', 'invalid'].includes(item.status)).length;
    const unresolvedDoi = (report.dois || []).filter(item => item.status !== 'found').length;
    return `<h3 class="panel-title">Přehled nálezů</h3><p class="panel-intro">Souhrn toho, co se podařilo z prezentace získat. Zelený stav znamená pouze úspěšnou technickou kontrolu, ne potvrzení pravdivosti obsahu.</p>
      <div class="finding-grid">
        ${finding('Obrázky', summary.image_count, 'Extrahované soubory s hashem a dostupnými metadaty.')}
        ${finding('Textová tvrzení', summary.claim_count, 'Kandidáti k ověření; žádné tvrzení není automaticky označeno za pravdivé.')}
        ${finding('Odkazy s problémem', broken, 'URL s chybou nebo bez dosažitelného serveru.')}
        ${finding('DOI bez shody', unresolvedDoi, 'Identifikátory, které Crossref nepotvrdil.')}
        ${finding('Vnitřní podobnost', summary.internal_similarity_pair_count, 'Dvojice snímků s překryvem alespoň 25 %.')}
      </div>
      <div class="audit-note"><strong>Kontrola podobnosti</strong>ClueFolio nově porovnává text mezi snímky stejné prezentace a upozorní na opakované pasáže. Toto interní skóre není shoda s internetem ani procento plagiátorství. Veřejné webové kandidáty hledá samostatně u vybraných tvrzení. Pro samostatnou kontrolu můžeš použít <a href="https://odevzdej.cz/" target="_blank" rel="noopener noreferrer">Odevzdej.cz ↗</a>.</div>
      <div class="audit-note"><strong>Interpretace výsledků</strong>Existence DOI nebo funkční URL potvrzuje pouze dostupnost bibliografického záznamu či serveru. Podporu konkrétního tvrzení je nutné ověřit v původním dokumentu.</div>`;
  }

  function slidesPanel() {
    const slides = report.slides || [];
    if (!slides.length) return empty('V prezentaci nebyly nalezeny žádné snímky.');
    return `<h3 class="panel-title">Obsah snímků</h3><p class="panel-intro">Text, poznámky prezentujícího a rozpoznaný text z obrázků. OCR může obsahovat chyby.</p>` + slides.map(slide => {
      const text = [slide.text, slide.notes ? `Poznámky: ${slide.notes}` : '', slide.ocr_text ? `Text z OCR: ${slide.ocr_text}` : ''].filter(Boolean).join('\n\n');
      return `<article class="slide-row"><div class="row-heading"><h3>Snímek ${slide.slide}</h3><span class="badge">${text ? 'Text extrahován' : 'Bez textu'}</span></div><p class="row-copy">${escapeHtml(text || 'Na snímku nebyl nalezen strojově čitelný text.')}</p></article>`;
    }).join('');
  }

  function imagesPanel() {
    const images = report.images || [];
    if (!images.length) return empty('V prezentaci nebyly nalezeny vložené rastrové obrázky. Vektorové prvky nebo pozadí mohou být součástí renderu snímku.');
    return `<h3 class="panel-title">Obrázky a jejich původ</h3><p class="panel-intro">Originální vložené soubory, metadata, hash a odkazy na ruční reverzní vyhledávání. Hash není identifikátor původního zdroje.</p>` + images.map((image, index) => {
      const dimension = image.dimensions ? image.dimensions.join(' × ') + ' px' : 'Rozměry nezjištěny';
      const data = safeDataUrl(image.download_data);
      const provenanceLabel = image.provenance_status === 'direct_link_found' ? 'Přímý odkaz nalezen' : image.provenance_status === 'slide_links_found' ? 'Nalezeny kontextové odkazy' : 'Zdrojový odkaz nenalezen';
      const provenanceClass = image.provenance_status === 'direct_link_found' ? 'ok' : 'warn';
      const sourceLinks = (image.source_candidates || []).map(source => `<div class="bibliography-entry"><strong>${escapeHtml(source.relation || 'Možný zdroj')}</strong><p><a href="${safeHttpUrl(source.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(source.url)} ↗</a></p></div>`).join('');
      return `<article class="image-row"><div class="row-heading"><h3>Obrázek ${index + 1} · snímek ${image.slide ?? 'neurčen'}</h3><span class="badge ${provenanceClass}">${provenanceLabel}</span></div>
        ${data ? `<img class="thumb" src="${data}" alt="Náhled extrahovaného obrázku ${index + 1}" loading="lazy">` : ''}
        <p class="row-copy">${escapeHtml(image.name)} · ${escapeHtml(dimension)} · ${escapeHtml(image.format || 'formát nezjištěn')}</p>
        <p class="row-meta">SHA-256: <span class="inline-code">${escapeHtml(image.sha256)}</span></p>
        <p class="row-meta">Perceptuální hash: <span class="inline-code">${escapeHtml(image.perceptual_hash || 'nedostupný')}</span> · přesné duplicity v souboru: ${Number(image.duplicate_count || 1)}</p>
        ${image.alt_text ? `<p class="row-meta">Alternativní text: ${escapeHtml(image.alt_text)}</p>` : ''}
        ${image.ocr_text ? `<p class="row-copy">Text rozpoznaný OCR: ${escapeHtml(image.ocr_text)}</p>` : ''}
        ${image.near_duplicate_images?.length ? `<p class="row-meta">Podobné obrázky v souboru: ${image.near_duplicate_images.map(escapeHtml).join(', ')}</p>` : ''}
        <p class="row-meta">${escapeHtml(image.provenance_note || '')}</p>${sourceLinks}
        ${(image.text_search_candidates || []).length ? `<h4 class="subheading">Kandidátní zdroje nalezené podle OCR / alternativního textu</h4>${image.text_search_candidates.map(source => `<div class="bibliography-entry"><strong>${escapeHtml(source.title)}</strong><p>${escapeHtml(source.snippet || '')}</p><p class="row-meta">Překryv textu: ${Number(source.query_overlap_percent || 0).toFixed(1)} % · textový kandidát, nikoli reverzní vyhledání obrázku</p><a href="${safeHttpUrl(source.url)}" target="_blank" rel="noopener noreferrer">Otevřít kandidátní stránku ↗</a></div>`).join('')}` : ''}
        <div class="action-links">${data ? `<a href="${data}" download="${escapeHtml(image.name)}">Stáhnout originál</a>` : ''}<a href="https://lens.google.com/upload" target="_blank" rel="noopener noreferrer">Nahrát do Google Lens ↗</a><a href="https://tineye.com/" target="_blank" rel="noopener noreferrer">Nahrát do TinEye ↗</a><a href="https://www.bing.com/visualsearch" target="_blank" rel="noopener noreferrer">Bing Visual Search ↗</a></div>
      </article>`;
    }).join('');
  }

  function sourcesPanel() {
    let html = `<h3 class="panel-title">Citace a zdroje</h3><p class="panel-intro">Síťově zkontrolováno ${report.summary.url_checked_count || 0} z ${report.summary.url_count || 0} URL a ${report.summary.doi_checked_count || 0} z ${report.summary.doi_count || 0} DOI. Dostupnost zdroje není potvrzením jeho relevance.</p>`;
    html += `<h4 class="subheading">DOI / Crossref</h4>`;
    html += (report.dois || []).map(item => `<article class="source-row"><div class="row-heading"><h3>${escapeHtml(item.doi)}</h3>${statusBadge(item.status)}</div><p class="row-copy">${escapeHtml(item.title || item.detail || 'Záznam nebyl nalezen.')}</p><p class="row-meta">${escapeHtml((item.authors || []).join('; '))}${item.year ? ` · ${escapeHtml(item.year)}` : ''}${item.container ? ` · ${escapeHtml(item.container)}` : ''}</p>${safeHttpUrl(item.url) ? `<div class="action-links"><a href="${safeHttpUrl(item.url)}" target="_blank" rel="noopener noreferrer">Otevřít DOI záznam ↗</a></div>` : ''}</article>`).join('') || emptyInline('DOI nebyla nalezena.');
    html += `<h4 class="subheading">URL</h4>`;
    html += (report.urls || []).map(item => `<article class="source-row"><div class="row-heading"><h3>${escapeHtml(item.url)}</h3>${statusBadge(item.status)}</div><p class="row-copy">${escapeHtml(item.detail || '')}</p>${item.redirect_target ? `<p class="row-meta">Přesměrování: ${escapeHtml(item.redirect_target)}</p>` : ''}<div class="action-links">${safeHttpUrl(item.url) ? `<a href="${safeHttpUrl(item.url)}" target="_blank" rel="noopener noreferrer">Otevřít odkaz ↗</a>` : ''}</div></article>`).join('') || emptyInline('URL nebyly nalezeny.');
    html += `<h4 class="subheading">Citace autor–rok</h4>`;
    html += (report.citation_candidates || []).map(item => {
      const matches = (item.bibliographic_matches || []).map(source => `<div class="bibliography-entry"><strong>${escapeHtml(source.title || 'Publikace bez názvu')}</strong>${source.year ? ` · ${escapeHtml(source.year)}` : ''}${source.doi ? ` · DOI ${escapeHtml(source.doi)}` : ''}<p>${escapeHtml((source.authors || []).join('; '))}</p>${source.query_overlap_percent !== undefined ? `<p class="row-meta">Textový překryv metadat: ${Number(source.query_overlap_percent).toFixed(1)} %</p>` : ''}${safeHttpUrl(source.url) ? `<a href="${safeHttpUrl(source.url)}" target="_blank" rel="noopener noreferrer">Otevřít kandidátní záznam ↗</a>` : ''}<p class="row-meta">${escapeHtml(source.relevance_note || '')}</p></div>`).join('');
      return `<article class="source-row"><div class="row-heading"><h3>Snímek ${item.slide}</h3><span class="badge ${matches ? 'ok' : 'warn'}">${matches ? 'Kandidáti nalezeni' : 'Bez spárovaného zdroje'}</span></div><p class="row-copy">${escapeHtml(item.text)}</p><p class="row-meta">${escapeHtml(item.note || '')}</p>${matches || '<p class="row-meta">Crossref nenašel jednoznačný bibliografický kandidát. Zkus vyhledat autora a název ručně.</p>'}</article>`;
    }).join('') || emptyInline('Nebyla rozpoznána citace autor–rok.');
    html += `<h4 class="subheading">Bibliografie – pracovní návrh ISO 690</h4>`;
    html += (report.bibliography || []).map(entry => `<div class="bibliography-entry">${escapeHtml(entry)}</div>`).join('') || emptyInline('Z metadat DOI se nepodařilo sestavit žádný záznam.');
    return html;
  }

  function claimsPanel() {
    const claims = report.claims || [];
    if (!claims.length) return empty('Nebyly nalezeny dostatečně dlouhé věty pro vytvoření kandidátů faktických tvrzení.');
    return `<h3 class="panel-title">Tvrzení, citace a nalezené zdroje</h3><p class="panel-intro">U každého tvrzení jsou uvedeny odkazy ze stejného snímku a kandidáti nalezení přes OpenAlex, Crossref a veřejné webové vyhledávání. Kandidát není potvrzením správnosti tvrzení.</p>` + claims.map(item => {
      const query = encodeURIComponent(item.search_query || item.claim || '');
      const renderSources = (items, label) => (items || []).map(source => `<div class="bibliography-entry"><strong>${escapeHtml(source.title || 'Zdroj bez názvu')}</strong>${source.year ? ` · ${escapeHtml(source.year)}` : ''}${source.doi ? ` · DOI ${escapeHtml(source.doi)}` : ''}<p>${escapeHtml(source.snippet || source.relevance_note || '')}</p>${source.query_overlap_percent !== undefined ? `<p class="row-meta">${escapeHtml(source.match_type || 'Textový překryv')}: ${Number(source.query_overlap_percent).toFixed(1)} %</p>` : ''}${safeHttpUrl(source.url) ? `<a href="${safeHttpUrl(source.url)}" target="_blank" rel="noopener noreferrer">Otevřít zdroj (${escapeHtml(label)}) ↗</a>` : ''}</div>`).join('');
      const slideRefs = (item.slide_source_references || []).map(ref => `<div class="bibliography-entry"><strong>${escapeHtml(ref.type)} · ${escapeHtml(ref.relation)}</strong><p><a href="${safeHttpUrl(ref.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(ref.url)} ↗</a></p></div>`).join('');
      const openAlex = renderSources(item.evidence, 'OpenAlex');
      const crossref = renderSources(item.bibliographic_candidates, 'Crossref');
      const webMatches = renderSources(item.web_matches, 'web');
      const total = (item.evidence || []).length + (item.bibliographic_candidates || []).length + (item.web_matches || []).length + (item.slide_source_references || []).length;
      return `<article class="claim-row"><div class="row-heading"><h3>Snímek ${item.slide} · ${escapeHtml({text: 'text', speaker_notes: 'poznámky', ocr: 'OCR'}[item.source_part] || 'text')}</h3><span class="badge ${total ? 'ok' : 'warn'}">${total ? `${total} zdrojových stop` : 'Zdroj nenalezen'}</span></div><p class="row-copy">${escapeHtml(item.claim)}</p><div class="action-links"><a href="https://www.google.com/search?q=${query}" target="_blank" rel="noopener noreferrer">Vyhledat přesnou větu ↗</a><a href="https://openalex.org/works?search=${query}" target="_blank" rel="noopener noreferrer">OpenAlex ↗</a></div>
        ${slideRefs ? `<h4 class="subheading">Odkazy uvedené na stejném snímku</h4>${slideRefs}` : ''}
        ${openAlex ? `<h4 class="subheading">Odborné publikace · OpenAlex</h4>${openAlex}` : ''}
        ${crossref ? `<h4 class="subheading">Bibliografické kandidáty · Crossref</h4>${crossref}` : ''}
        ${webMatches ? `<h4 class="subheading">Veřejné webové shody</h4>${webMatches}` : ''}
        ${!total ? `<p class="row-meta">${item.source_search_performed ? 'Automatické vyhledávání nevrátilo použitelný zdroj. To neznamená, že zdroj neexistuje.' : 'Vyhledávání pro toto tvrzení nebylo provedeno kvůli limitu.'}</p>` : ''}
      </article>`;
    }).join('');
  }

  function similarityPanel() {
    const data = report.internal_similarity || { pairs: [], repeated_sentences: [] };
    const pairs = data.pairs || [];
    const repeated = data.repeated_sentences || [];
    let html = `<h3 class="panel-title">Podobnost uvnitř prezentace</h3><p class="panel-intro">Porovnání textu mezi snímky jednoho nahraného souboru. Skóre je Jaccardův překryv normalizovaných obsahových slov, nikoli procento plagiátorství nebo podobnosti vůči internetu.</p>`;
    html += `<div class="finding-grid">${finding('Podobné dvojice snímků', pairs.length, 'Překryv alespoň 25 %.')}${finding('Opakované věty', repeated.length, 'Stejná normalizovaná věta na více snímcích.')}${finding('Nejvyšší překryv', `${report.summary.max_internal_similarity || 0} %`, 'Pouze mezi snímky této prezentace.')}</div>`;
    html += `<h4 class="subheading">Podobné dvojice snímků</h4>`;
    html += pairs.map(item => `<article class="source-row"><div class="row-heading"><h3>Snímek ${item.slide_a} ↔ snímek ${item.slide_b}</h3><span class="badge ${item.overlap_percent >= 60 ? 'warn' : ''}">${Number(item.overlap_percent).toFixed(1)} % překryv</span></div><p class="row-meta">${escapeHtml(item.method || '')}</p><p class="row-meta">${escapeHtml(item.note || '')}</p></article>`).join('') || emptyInline('Nebyly nalezeny dvojice snímků s překryvem alespoň 25 %.');
    html += `<h4 class="subheading">Opakované věty</h4>`;
    html += repeated.map(item => `<article class="source-row"><p class="row-copy">${escapeHtml(item.sentence)}</p><p class="row-meta">Nalezeno na snímcích: ${item.slides.map(Number).join(', ')}</p></article>`).join('') || emptyInline('Nebyla nalezena stejná věta na více snímcích.');
    html += `<div class="audit-note"><strong>Důležité omezení</strong>Vysoká podobnost může být záměrná (například opakované nadpisy, definice nebo shrnutí). Nízká podobnost neznamená, že text není převzatý. Tato funkce porovnává pouze obsah nahraného souboru.</div>`;
    return html;
  }

  function finding(label, value, note) { return `<div class="finding"><div class="finding-label">${escapeHtml(label)}</div><div class="finding-value">${escapeHtml(value ?? 0)}</div><div class="finding-note">${escapeHtml(note)}</div></div>`; }
  function statusBadge(status) {
    const cls = status === 'found' || status === 'reachable' ? 'ok' : ['not_found', 'http_error', 'invalid', 'unreachable'].includes(status) ? 'bad' : 'warn';
    const labels = { found: 'Záznam nalezen', reachable: 'Server dostupný', not_found: 'Nenalezeno', http_error: 'HTTP chyba', invalid: 'Neplatný odkaz', unreachable: 'Nedostupné', redirect: 'Přesměrování', blocked: 'Blokováno', lookup_error: 'Chyba kontroly', not_checked: 'Neověřeno' };
    return `<span class="badge ${cls}">${escapeHtml(labels[status] || status || 'Neznámý stav')}</span>`;
  }
  function empty(message) { return `<div class="empty-state">${escapeHtml(message)}</div>`; }
  function emptyInline(message) { return `<p class="row-meta">${escapeHtml(message)}</p>`; }
  function showError(message) { $('error-message').textContent = message; $('error').classList.remove('hidden'); }
  function formatBytes(bytes) { return bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(0)} KB` : `${(bytes / 1024 / 1024).toFixed(2)} MB`; }
  function escapeHtml(value) { return String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]); }
  function safeHttpUrl(value) {
    try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? escapeHtml(url.href) : ''; }
    catch { return ''; }
  }
  function safeDataUrl(value) { return typeof value === 'string' && /^data:image\/(png|jpeg|gif|webp|bmp);base64,[A-Za-z0-9+/=]+$/i.test(value) ? value : ''; }
})();
