# ANyD · Design System Specification — WHOOP × ANyD 2026 (`DESIGN_SYSTEM.md`)

Especificación visual oficial de **Agente ANyD** (dueño: `gestion_plataforma/`). Hoja maestra única: [`static/anyd-lovable.css`](static/anyd-lovable.css) (`?v=20261226-m1`). Shell compartido: [`templates/_lovable_nav.html`](templates/_lovable_nav.html).

## 1. Principios (Cero plantilla IA)
- **Estética:** telemetría deportiva WHOOP × identidad ANyD 2026 Petróleo & Aluminio.
- **Geometría:** radios arquitectónicos `4–6 px`, bordes hairline `1 px`, cero sombras blandas flotantes.
- **Prohibiciones:** cero `Inter`/`Montserrat`/`Rubik`/`Plus Jakarta Sans`/`IBM Plex Sans`/`Lato`, cero barras laterales gruesas de color (`border-left > 1px`), cero pills/cajas pastel arcoíris, cero emojis como iconos UI.
- **Color con disciplina:** superficies neutras + **un único acento vivo** (`#0686CC` claro / `#38BDF8` oscuro) reservado a foco, estado activo y CTA principal.

## 2. Tokens Cromáticos
| Token | Claro (`light`) | Oscuro (`dark`) | Uso |
|---|---|---|---|
| `--lv-canvas` | `#F5F6F8` | `#080D11` | Lienzo global (alias `--lv-bg`) |
| `--lv-surface` | `#FFFFFF` | `#0E161C` | Tarjetas, paneles, tablas |
| `--lv-bento` | `#EEF1F4` | `#131E26` | Chips neutros, cabeceras de tabla, hover |
| `--lv-ink` | `#0B1218` | `#F2F5F7` | Texto primario / cifras |
| `--lv-muted` | `#4A5965` | `#9AA9B5` | Etiquetas y texto secundario |
| `--lv-subtle` | `#697885` | `#7A8A97` | Metadatos y placeholders |
| `--lv-border` | `#DDE3E9` | `rgba(255,255,255,0.10)` | Borde hairline `1 px` |
| `--lv-border-strong` | `#C5CFD8` | `rgba(255,255,255,0.18)` | Hover / activo neutro |
| `--lv-brand-vivid` | `#0686CC` | `#38BDF8` | Único acento vivo |

## 3. Tipografía
- **UI, cuerpo, nombres de reservas, tablas, inputs:** `'Barlow', -apple-system, BlinkMacSystemFont, sans-serif` (400–700).
- **Títulos `h1` y grandes cifras KPI:** `'Barlow Condensed', 'Barlow', sans-serif` (600–700, `uppercase` en `h1`, `font-variant-numeric: tabular-nums`).
- **Código / IDs / logs técnicos (solo `/agente`):** `'JetBrains Mono', ui-monospace, monospace`.

## 4. Arquitectura de Layout
- **Barra superior unificada (`_lovable_nav.html`):** logo negativo ANyD + 5 enlaces (`Bonos`, `Reservas`, `Deportistas`, `Patrones`, `Copiloto IA`) + `Sin bono`, `Portal`, toggle claro/oscuro, chip `Román` + logout.
- **Responsive 3 viewports (obligatorio):**
  - **Portátil / Escritorio (`1280×800`, `1440×900`):** layout completo multi-columna, tablas CRM, semana FullCalendar, sidebar táctico y Tanita USB sin regresiones.
  - **Tablet (`768×1024`):** cuadrículas adaptadas a 2 columnas con `0px` desbordamiento horizontal.
  - **Móvil (`390×844`, `360×800`):** barra inferior flotante `.lv-mobile-bar` con `safe-area-inset-bottom`, `100dvh`, inputs `16px` (sin zoom iOS), objetivos táctiles `>= 44px`, modales como bottom sheets y `scrollWidth <= clientWidth` obligatorio.
- **PWA instalable:** `/manifest.json`, `/sw.js` (network-only), iconos `icon-192.png` / `icon-512.png`, `viewport-fit=cover`, `theme-color: #071B26`.
- **Subheaders funcionales:** las vistas con controles propios (`/consulta`, `/patrones-nutricionales`, `/tanita`, `/agente`) conservan sus `id`/`onclick` en una barra compacta de `1 px` bajo `_lovable_nav.html`, sin duplicar enlaces globales.
- **Vistas sin navegación interna:** `/login` y `/reservar` (portal público).
- **Favicon:** `<link rel="icon" type="image/svg+xml" href="/static/branding/anyd-isotipo-solo.svg">` en todas las plantillas (evita 404 en `/favicon.ico`).

## 5. Clases de Página (`body.lv-body`)
- `/bonos`: `lv-body`
- `/admin`: `lv-body lv-agenda-page`
- `/`: `lv-body lv-page-index`
- `/consulta`: `lv-body lv-page-consulta`
- `/patrones-nutricionales`: `lv-body lv-page-dietas`
- `/agente`: `lv-body lv-page-agente`
- `/tanita`: `lv-body lv-page-tanita`
- `/nuevo-paciente`: `lv-body lv-page-alta`
- `/evolutivo`: `lv-body lv-page-evolutivo`
- `/login`: `lv-body lv-page-login`
- `/reservar`: `lv-body lv-page-reservar`
- **Plantillas protegidas (imprimibles/PDF, NO tocar UI):** `anamnesis.html`, `informe_evolutivo.html`.
