(function () {
    'use strict';

    const MONTHS_ES = [
        'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
        'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'
    ];
    const WEEKDAYS_ES = ['L', 'M', 'X', 'J', 'V', 'S', 'D'];

    let overlay = null;
    let sheet = null;
    let activeCleanup = null;

    function ensureOverlay() {
        if (overlay) return;
        overlay = document.createElement('div');
        overlay.className = 'ap-overlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.innerHTML = '<div class="ap-sheet" onclick="event.stopPropagation()"></div>';
        overlay.addEventListener('click', closePicker);
        document.body.appendChild(overlay);
        sheet = overlay.querySelector('.ap-sheet');
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && overlay.classList.contains('open')) {
                e.stopPropagation();
                closePicker();
            }
        });
    }

    function closePicker() {
        if (!overlay) return;
        overlay.classList.remove('open');
        if (typeof activeCleanup === 'function') {
            activeCleanup();
            activeCleanup = null;
        }
    }

    function pad2(n) {
        return String(n).padStart(2, '0');
    }

    function esc(str) {
        return String(str ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function getFieldLabel(el) {
        if (el.id) {
            const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
            if (lbl && lbl.textContent.trim()) return lbl.textContent.trim();
        }
        const field = el.closest('.field');
        const lbl = field ? field.querySelector('label') : null;
        return (lbl && lbl.textContent.trim()) || 'Seleccionar';
    }

    function fmtDateDisplay(iso) {
        if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return 'dd/mm/aaaa';
        const parts = iso.split('-');
        return `${parts[2]}/${parts[1]}/${parts[0]}`;
    }

    function emitChange(el) {
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function openSelectPicker(el) {
        ensureOverlay();
        const label = getFieldLabel(el);
        const options = Array.from(el.options).filter(o => !o.disabled);
        const currentVal = el.value;

        sheet.innerHTML = `
            <div class="ap-head">
                <div class="ap-title">${esc(label)}</div>
                <button type="button" class="ap-close" aria-label="Cerrar">×</button>
            </div>
            <div class="ap-options">
                ${options.map(o => `
                    <button type="button" class="ap-option ${o.value === currentVal ? 'selected' : ''}" data-val="${esc(o.value)}">
                        <span>${esc(o.textContent)}</span>
                        <span class="ap-check" aria-hidden="true">${o.value === currentVal ? '✓' : ''}</span>
                    </button>
                `).join('')}
            </div>
        `;
        sheet.querySelector('.ap-close').addEventListener('click', closePicker);
        sheet.querySelectorAll('.ap-option').forEach(btn => {
            btn.addEventListener('click', function () {
                el.value = btn.getAttribute('data-val');
                emitChange(el);
                syncTrigger(el);
                closePicker();
            });
        });
        overlay.classList.add('open');
    }

    function openDatePicker(el) {
        ensureOverlay();
        const label = getFieldLabel(el);
        const today = new Date();
        const isoToday = `${today.getFullYear()}-${pad2(today.getMonth() + 1)}-${pad2(today.getDate())}`;
        let selectedIso = /^\d{4}-\d{2}-\d{2}$/.test(el.value) ? el.value : isoToday;
        let viewYear = parseInt(selectedIso.slice(0, 4), 10);
        let viewMonth = parseInt(selectedIso.slice(5, 7), 10) - 1;

        function render() {
            const first = new Date(viewYear, viewMonth, 1);
            const startOffset = (first.getDay() + 6) % 7; // Lunes = 0
            const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
            let cells = '';
            for (let i = 0; i < startOffset; i++) {
                cells += '<span class="ap-day empty"></span>';
            }
            for (let d = 1; d <= daysInMonth; d++) {
                const iso = `${viewYear}-${pad2(viewMonth + 1)}-${pad2(d)}`;
                const cls = [
                    'ap-day',
                    iso === selectedIso ? 'selected' : '',
                    iso === isoToday ? 'today' : ''
                ].filter(Boolean).join(' ');
                cells += `<button type="button" class="${cls}" data-iso="${iso}">${d}</button>`;
            }

            sheet.innerHTML = `
                <div class="ap-head">
                    <div class="ap-title">${esc(label)}</div>
                    <button type="button" class="ap-close" aria-label="Cerrar">×</button>
                </div>
                <div class="ap-cal-nav">
                    <button type="button" class="ap-nav-btn" data-nav="-1" aria-label="Mes anterior">‹</button>
                    <div class="ap-cal-month">${MONTHS_ES[viewMonth]} ${viewYear}</div>
                    <button type="button" class="ap-nav-btn" data-nav="1" aria-label="Mes siguiente">›</button>
                </div>
                <div class="ap-weekdays">${WEEKDAYS_ES.map(w => `<span>${w}</span>`).join('')}</div>
                <div class="ap-days">${cells}</div>
                <div class="ap-foot">
                    <button type="button" class="btn btn-secondary btn-sm" data-act="today">Hoy</button>
                    <button type="button" class="btn btn-primary btn-sm" data-act="ok">Confirmar</button>
                </div>
            `;
            sheet.querySelector('.ap-close').addEventListener('click', closePicker);
            sheet.querySelectorAll('.ap-nav-btn').forEach(b => {
                b.addEventListener('click', () => {
                    viewMonth += parseInt(b.getAttribute('data-nav'), 10);
                    if (viewMonth < 0) { viewMonth = 11; viewYear--; }
                    if (viewMonth > 11) { viewMonth = 0; viewYear++; }
                    render();
                });
            });
            sheet.querySelectorAll('.ap-day[data-iso]').forEach(b => {
                b.addEventListener('click', () => {
                    selectedIso = b.getAttribute('data-iso');
                    el.value = selectedIso;
                    emitChange(el);
                    syncTrigger(el);
                    closePicker();
                });
            });
            sheet.querySelector('[data-act="today"]').addEventListener('click', () => {
                selectedIso = isoToday;
                el.value = selectedIso;
                emitChange(el);
                syncTrigger(el);
                closePicker();
            });
            sheet.querySelector('[data-act="ok"]').addEventListener('click', () => {
                el.value = selectedIso;
                emitChange(el);
                syncTrigger(el);
                closePicker();
            });
        }

        render();
        overlay.classList.add('open');
    }

    function openTimePicker(el) {
        ensureOverlay();
        const label = getFieldLabel(el);
        const now = new Date();
        const match = /^(\d{2}):(\d{2})$/.exec(el.value || '');
        let selH = match ? parseInt(match[1], 10) : now.getHours();
        let selM = match ? parseInt(match[2], 10) : now.getMinutes();

        const hoursHtml = Array.from({ length: 24 }, (_, h) =>
            `<button type="button" class="ap-tcell ${h === selH ? 'selected' : ''}" data-h="${h}">${pad2(h)}</button>`
        ).join('');
        const minsHtml = Array.from({ length: 60 }, (_, m) =>
            `<button type="button" class="ap-tcell ${m === selM ? 'selected' : ''}" data-m="${m}">${pad2(m)}</button>`
        ).join('');

        sheet.innerHTML = `
            <div class="ap-head">
                <div class="ap-title">${esc(label)}</div>
                <button type="button" class="ap-close" aria-label="Cerrar">×</button>
            </div>
            <div class="ap-time-display tabular" id="ap-time-preview">${pad2(selH)}:${pad2(selM)}</div>
            <div class="ap-time-grid">
                <div class="ap-time-col">
                    <div class="ap-time-col-lbl">Hora</div>
                    <div class="ap-time-list" id="ap-h-list">${hoursHtml}</div>
                </div>
                <div class="ap-time-col">
                    <div class="ap-time-col-lbl">Minutos</div>
                    <div class="ap-time-list" id="ap-m-list">${minsHtml}</div>
                </div>
            </div>
            <div class="ap-foot">
                <button type="button" class="btn btn-secondary btn-sm" data-act="now">Ahora</button>
                <button type="button" class="btn btn-primary btn-sm" data-act="ok">Confirmar</button>
            </div>
        `;

        const preview = sheet.querySelector('#ap-time-preview');
        const hList = sheet.querySelector('#ap-h-list');
        const mList = sheet.querySelector('#ap-m-list');

        function updatePreview() {
            preview.textContent = `${pad2(selH)}:${pad2(selM)}`;
        }

        sheet.querySelector('.ap-close').addEventListener('click', closePicker);
        hList.querySelectorAll('.ap-tcell').forEach(b => {
            b.addEventListener('click', () => {
                hList.querySelectorAll('.ap-tcell').forEach(x => x.classList.remove('selected'));
                b.classList.add('selected');
                selH = parseInt(b.getAttribute('data-h'), 10);
                updatePreview();
            });
        });
        mList.querySelectorAll('.ap-tcell').forEach(b => {
            b.addEventListener('click', () => {
                mList.querySelectorAll('.ap-tcell').forEach(x => x.classList.remove('selected'));
                b.classList.add('selected');
                selM = parseInt(b.getAttribute('data-m'), 10);
                updatePreview();
            });
        });
        sheet.querySelector('[data-act="now"]').addEventListener('click', () => {
            const d = new Date();
            el.value = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
            emitChange(el);
            syncTrigger(el);
            closePicker();
        });
        sheet.querySelector('[data-act="ok"]').addEventListener('click', () => {
            el.value = `${pad2(selH)}:${pad2(selM)}`;
            emitChange(el);
            syncTrigger(el);
            closePicker();
        });

        overlay.classList.add('open');
        requestAnimationFrame(() => {
            hList.querySelector('.selected')?.scrollIntoView({ block: 'center' });
            mList.querySelector('.selected')?.scrollIntoView({ block: 'center' });
        });
    }

    function syncTrigger(el) {
        const trig = el._apTrigger;
        if (!trig) return;
        const txt = trig.querySelector('.ap-trigger-text');
        if (!txt) return;
        if (el.tagName === 'SELECT') {
            const opt = el.options[el.selectedIndex];
            txt.textContent = opt ? opt.textContent : 'Seleccionar';
        } else if (el.type === 'date') {
            txt.textContent = fmtDateDisplay(el.value);
            txt.classList.toggle('placeholder', !el.value);
        } else if (el.type === 'time') {
            txt.textContent = el.value || 'HH:MM';
            txt.classList.toggle('placeholder', !el.value);
        }
    }

    function enhanceControl(el) {
        if (!el || el.dataset.apEnhanced === '1') return;
        if (el.tagName !== 'SELECT' && el.type !== 'date' && el.type !== 'time') return;

        el.dataset.apEnhanced = '1';
        el.classList.add('ap-native-hidden');

        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'ap-trigger input-control tabular';
        const iconSvg = el.type === 'date'
            ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" width="16" height="16"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>'
            : el.type === 'time'
                ? '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" width="16" height="16"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 15"/></svg>'
                : '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="15" height="15"><polyline points="6 9 12 15 18 9"/></svg>';

        btn.innerHTML = `<span class="ap-trigger-text"></span><span class="ap-trigger-icon" aria-hidden="true">${iconSvg}</span>`;
        el._apTrigger = btn;
        el.insertAdjacentElement('afterend', btn);

        btn.addEventListener('click', function () {
            if (el.disabled) return;
            if (el.tagName === 'SELECT') openSelectPicker(el);
            else if (el.type === 'date') openDatePicker(el);
            else if (el.type === 'time') openTimePicker(el);
        });

        el.addEventListener('change', () => syncTrigger(el));
        syncTrigger(el);
    }

    function scan(root) {
        const scope = root || document;
        scope.querySelectorAll('.drawer-panel select, .drawer-panel input[type="date"], .drawer-panel input[type="time"]').forEach(enhanceControl);
    }

    function refreshAll() {
        document.querySelectorAll('[data-ap-enhanced="1"]').forEach(syncTrigger);
    }

    // Interceptar cambios programáticos de .value para mantener el botón sincronizado
    function patchValueSync() {
        const openOrig = window.openDrawer;
        if (typeof openOrig === 'function') {
            window.openDrawer = function () {
                const res = openOrig.apply(this, arguments);
                scan(document);
                refreshAll();
                return res;
            };
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        scan(document);
        patchValueSync();
        const mo = new MutationObserver(() => {
            scan(document);
        });
        document.querySelectorAll('.drawer-panel').forEach(p => {
            mo.observe(p, { childList: true, subtree: true });
        });
        window.addEventListener('focus', refreshAll);
    });

    window.AnydPickers = { scan, refreshAll, closePicker };
})();
