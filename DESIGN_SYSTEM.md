# ANyD · Design System Specification (`DESIGN_SYSTEM.md`)

Especificación técnica y visual del sistema de diseño de **ANyD Nutricionistas** (CRM clínico, Gestión de Bonos, Agenda/Reservas y Consola Agéntica), alineada con los principios de **shadcn/ui** (tokens semánticos, composición, accesibilidad) y **UI/UX Pro Max** (jerarquía visual, contraste WCAG AA/AAA ≥ 4.5:1, eliminación de emojis como iconos).

---

## 1. Auditoría de Stack Actual
- **Backend y motor de vistas:** FastAPI + Jinja2 (`templates/*.html`) + Vanilla JS + CSS (`static/anyd-crm.css`, 36.7 KB).
- **Ausencia de bundler JS:** No existe `package.json` ni `tailwind.config.*` en el repositorio.
- **Deuda técnica detectada:**
  1. Plantillas HTML monolíticas (`admin.html` 366 KB, `dietas.html` 367 KB, `bonos.html` 142 KB) con CSS `<style>` inline duplicado y lógica JS acoplada al DOM.
  2. Inconsistencias entre páginas: barra superior duplicada manualmente entre `admin.html` y `bonos.html` (mientras `_sidebar.html` no gobierna el shell unificado).
  3. Uso residual de emojis en navegación y tarjetas (`🎟️`, `📅`, `👥`, `🥗`) en lugar de iconografía SVG consistente (Lucide).
  4. Ausencia de modo oscuro nativo (`[data-theme="dark"]`), de tokens explícitos para estados del agente IA y de *skeleton loaders* unificados.

---

## 2. Tokens Cromáticos (Tono Agencia / Editorial · Light & Dark Mode)
Paleta con contraste editorial de estudio profesional: sidebar profundo (`#0F172A`), lienzo cálido-neutro (`#F6F7FB`), tarjeta destacada financiera oscura y acentos cromáticos intencionales (Cobalto ANyD, Índigo editorial, Esmeralda profundo, Terracota/Ámbar y Teal). Todos los componentes consumen variables semánticas (`var(--token)`).

```css
:root,
[data-theme="light"] {
  /* Superficies */
  --background: #F6F7FB;
  --surface: #FFFFFF;
  --surface-subtle: #EEF1F6;
  --surface-hover: #F8FAFC;
  --sidebar: #0F172A;
  --sidebar-foreground: #E2E8F0;
  --sidebar-muted: #94A3B8;
  --sidebar-hover: rgba(255, 255, 255, 0.08);
  --sidebar-active: rgba(14, 165, 233, 0.18);

  /* Bordes */
  --border: #E2E8F0;
  --border-strong: #CBD5E1;
  --ring: #0086CD;

  /* Texto (Contraste >= 4.5:1) */
  --foreground: #0F172A;
  --foreground-secondary: #334155;
  --muted-foreground: #64748B;

  /* Marca y Acentos de Agencia */
  --primary: #0086CD;
  --primary-hover: #0273B0;
  --primary-foreground: #FFFFFF;
  --primary-soft: #E0F2FE;
  --accent-indigo: #4F46E5;
  --accent-indigo-soft: #EEF2FF;
  --accent-teal: #0D9488;
  --accent-teal-soft: #CCFBF1;
  --accent-coral: #E11D48;

  /* Pipeline CRM & Bonos */
  --crm-active-bg: #DCFCE7;
  --crm-active-fg: #166534;
  --crm-active-border: #86EFAC;
  --crm-warning-bg: #FEF3C7;
  --crm-warning-fg: #92400E;
  --crm-warning-border: #FCD34D;
  --crm-danger-bg: #FFE4E6;
  --crm-danger-fg: #9F1239;
  --crm-danger-border: #FDA4AF;
  --crm-neutral-bg: #EEF1F6;
  --crm-neutral-fg: #334155;

  /* Estados Semánticos del Agente IA */
  --agent-idle-bg: #EEF1F6;
  --agent-idle-fg: #475569;
  --agent-thinking-bg: #EEF2FF;
  --agent-thinking-fg: #4338CA;
  --agent-executing-bg: #DCFCE7;
  --agent-executing-fg: #166534;
  --agent-error-bg: #FFE4E6;
  --agent-error-fg: #9F1239;
}

[data-theme="dark"] {
  --background: #0B1120;
  --surface: #111827;
  --surface-subtle: #1E293B;
  --surface-hover: #1E293B;
  --sidebar: #0F172A;

  --border: #1E293B;
  --border-strong: #334155;
  --ring: #38BDF8;

  --foreground: #F8FAFC;
  --foreground-secondary: #CBD5E1;
  --muted-foreground: #94A3B8;

  --primary: #0EA5E9;
  --primary-hover: #0284C7;
  --primary-foreground: #0B1120;
  --primary-soft: rgba(14, 165, 233, 0.14);

  --crm-active-bg: rgba(16, 185, 129, 0.14);
  --crm-active-fg: #34D399;
  --crm-active-border: rgba(16, 185, 129, 0.35);
  --crm-warning-bg: rgba(245, 158, 11, 0.14);
  --crm-warning-fg: #FBBF24;
  --crm-warning-border: rgba(245, 158, 11, 0.35);
  --crm-danger-bg: rgba(239, 68, 68, 0.14);
  --crm-danger-fg: #F87171;
  --crm-danger-border: rgba(239, 68, 68, 0.35);
  --crm-neutral-bg: #1E293B;
  --crm-neutral-fg: #CBD5E1;

  --agent-idle-bg: #1E293B;
  --agent-idle-fg: #94A3B8;
  --agent-thinking-bg: rgba(59, 130, 246, 0.16);
  --agent-thinking-fg: #60A5FA;
  --agent-executing-bg: rgba(16, 185, 129, 0.16);
  --agent-executing-fg: #34D399;
  --agent-error-bg: rgba(239, 68, 68, 0.16);
  --agent-error-fg: #F87171;
}
```

---

## 3. Tipografía y Escala Modular
- **Interfaz:** `'Inter', -apple-system, BlinkMacSystemFont, sans-serif` (cuerpo base `14px`, mínimo `12px` en metadatos; `line-height: 1.5`).
- **Monoespaciada (IDs, pedidos `#25783`, logs del agente, tiempos):** `'JetBrains Mono', ui-monospace, SFMono-Regular, monospace`.
- **Datos numéricos / financieros / CRM:** obligatorio `font-variant-numeric: tabular-nums`.
- **Escala:**
  - `text-xs`: `12px` (metadatos, timestamps, badges)
  - `text-sm`: `13px–14px` (celdas de tabla, formularios, botones)
  - `text-base`: `15px–16px` (títulos de panel, subtítulos)
  - `text-xl`: `20px–24px` (título de vista, métricas KPI)

---

## 4. Arquitectura de Layout (App Shell Unificado)
1. **Sidebar Colapsable (`240px` expandida / `64px` colapsada):**
   - Navegación fija ordenada por flujo clínico:
     1. **Bonos** (`/bonos`)
     2. **Reservas** (`/admin`)
     3. **Pacientes 360°** (`/consulta`)
     4. **Patrones** (`/patrones-nutricionales`)
     5. **Copiloto IA** (`/agente`)
   - En móvil (`< 768px`): drawer deslizable con `aria-label` y foco gestionado.
2. **Cabecera Contextual (`56px`):**
   - Título de vista + breadcrumb, buscador rápido (`Ctrl+K`), indicador de estado del Agente IA, toggle Light/Dark y perfil del profesional (`Román Illescas · Col. MAD00274`).
3. **Área de Trabajo Fluida:**
   - Contenedor máximo `1440px` con grid de métricas KPI (`4` columnas desktop, `2` tablet, `1` móvil) y superficie principal de datos sin bordes de colores ni gradientes decorativos.
4. **Paneles Laterales (Drawers / Sheets `480px–540px`):**
   - Inspección profunda (detalle/edición de bono, sesiones realizadas, reservas del paciente, trazas del agente) sin abandonar la tabla ni perder filtros.
   - Todo modal/drawer requiere `role="dialog"`, título accesible y cierre con `Escape`.

---

## 5. Patrones de Interacción y Calidad
- **Iconografía:** Solo SVG (Lucide, `16px–20px`, `stroke-width: 1.75`), cero emojis en controles UI.
- **Skeleton Loaders:** Bloques `.skeleton` animados (`prefers-reduced-motion` respetado) en cargas asíncronas (calendario, finanzas, IMAP, respuestas del agente).
- **Empty States Accionables:** Icono neutro + título claro + 1 línea explicativa + botón de acción primaria (ej. *"Sin bonos caducados"* o *"Sincronizar correo"*).
- **Optimistic UI:** Al firmar/editar/quitar sesiones o reprogramar citas, actualizar la fila o badge de forma inmediata con rollback y toast claro si el backend devuelve error.
- **Microtransiciones:** `150ms–200ms cubic-bezier(0.16, 1, 0.3, 1)` en hovers, drawers y cambios de tab; nunca animar `width`/`height` de tablas pesadas.
- **Accesibilidad:** Objetivo táctil mínimo `36px–44px` en botones primarios/icono, `focus-visible` con `2px solid var(--ring)` y `aria-label` en botones de solo icono.
