"""
Shared theme selector, Tailwind/Chart.js head assets, and hotspot defaults
for both the standalone Canvas app and the local Web Preview server.
"""

from typing import Dict

DEFAULT_HOTSPOT_AGGS: Dict[str, Dict[str, float]] = {
    "FL": {"mean_risk": 0.88, "mean_aqi": 135.5, "median_cost": 10796.0},
    "CA": {"mean_risk": 0.82, "mean_aqi": 132.1, "median_cost": 8920.0},
    "TX": {"mean_risk": 0.83, "mean_aqi": 114.1, "median_cost": 8783.0},
}

# Synchronous pre-paint theme bootstrap prevents light/dark FOUC before stylesheets render.
THEME_HEAD_SCRIPT = """  <script>
    (function () {
      let pref = 'system';
      try {
        const stored = localStorage.getItem('ph-theme');
        if (stored === 'light' || stored === 'dark' || stored === 'system') pref = stored;
      } catch (_) {}
      const prefersDark = Boolean(
        window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches
      );
      const isDark = pref === 'dark' || (pref === 'system' && prefersDark);
      document.documentElement.classList.toggle('dark', isDark);
      document.documentElement.classList.toggle('light', !isDark);
    })();
  </script>"""

TAILWIND_CDN_HEAD = """  <!-- Tailwind CSS & Chart.js CDN -->
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <script>
    if (typeof tailwind !== 'undefined') {
      tailwind.config = { darkMode: 'class' };
    }
  </script>"""


def render_theme_selector_css(
    selector_radius: str = "0.5rem",
    btn_size: str = "30px",
    btn_radius: str = "0.375rem",
) -> str:
    """Returns scoped CSS for the icon-only 3-way Light / Dark / System selector."""
    return f"""    .theme-selector {{
      display: inline-flex;
      align-items: center;
      gap: 2px;
      padding: 2px;
      border-radius: {selector_radius};
    }}
    .light .theme-selector {{
      background-color: #f1f5f9;
      border: 1px solid #e2e8f0;
    }}
    .dark .theme-selector {{
      background-color: #1e293b;
      border: 1px solid #334155;
    }}
    .theme-selector-btn {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: {btn_size};
      height: {btn_size};
      padding: 0;
      border: 0;
      border-radius: {btn_radius};
      background: transparent;
      cursor: pointer;
      transition: background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
    }}
    .light .theme-selector-btn {{
      color: #64748b;
    }}
    .light .theme-selector-btn:hover {{
      color: #0f172a;
      background-color: #e2e8f0;
    }}
    .light .theme-selector-btn.active,
    .light .theme-selector-btn[aria-pressed="true"] {{
      background-color: #ffffff;
      color: #2563eb;
      box-shadow: 0 1px 2px 0 rgb(0 0 0 / 0.08);
    }}
    .dark .theme-selector-btn {{
      color: #94a3b8;
    }}
    .dark .theme-selector-btn:hover {{
      color: #f8fafc;
      background-color: #334155;
    }}
    .dark .theme-selector-btn.active,
    .dark .theme-selector-btn[aria-pressed="true"] {{
      background-color: #0f172a;
      color: #60a5fa;
      box-shadow: 0 1px 2px 0 rgb(0 0 0 / 0.35);
    }}
    .theme-selector-btn:focus-visible {{
      outline: 2px solid #3b82f6;
      outline-offset: 1px;
    }}"""


def render_theme_selector_html(extra_class: str = "") -> str:
    """Returns icon-only 3-way Light / Dark / System selector markup with inline SVGs."""
    cls = f"theme-selector {extra_class}".strip()
    return f"""        <div id="themeSelector" class="{cls}" role="group" aria-label="Color theme">
          <button type="button" id="themeBtnLight" class="theme-selector-btn" data-theme="light" title="Light theme" aria-label="Light theme" aria-pressed="false">
            <svg viewBox="0 0 24 24" aria-hidden="true" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="12" cy="12" r="4"></circle>
              <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"></path>
            </svg>
          </button>
          <button type="button" id="themeBtnDark" class="theme-selector-btn" data-theme="dark" title="Dark theme" aria-label="Dark theme" aria-pressed="false">
            <svg viewBox="0 0 24 24" aria-hidden="true" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path>
            </svg>
          </button>
          <button type="button" id="themeBtnSystem" class="theme-selector-btn" data-theme="system" title="System theme" aria-label="System theme" aria-pressed="false">
            <svg viewBox="0 0 24 24" aria-hidden="true" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <rect x="2" y="3" width="20" height="14" rx="2"></rect>
              <path d="M8 21h8M12 17v4"></path>
            </svg>
          </button>
        </div>"""


CHART_THEME_HELPER_JS = """    function getChartThemeColors() {
      const isDark = document.documentElement.classList.contains('dark');
      return {
        textColor: isDark ? '#cbd5e1' : '#475569',
        gridColor: isDark ? '#1e293b' : '#f1f5f9',
      };
    }

    function applyThemeToCharts(charts) {
      const { textColor, gridColor } = getChartThemeColors();
      charts.forEach(chart => {
        if (!chart || !chart.options) return;
        if (chart.options.plugins && chart.options.plugins.legend && chart.options.plugins.legend.labels) {
          chart.options.plugins.legend.labels.color = textColor;
        }
        if (chart.options.scales) {
          Object.entries(chart.options.scales).forEach(([axisId, scale]) => {
            if (scale.ticks && axisId !== 'y1') scale.ticks.color = textColor;
            if (scale.grid && scale.grid.display !== false) scale.grid.color = gridColor;
          });
        }
        chart.update('none');
      });
    }"""


def render_theme_controller_js(on_change_expr: str) -> str:
    """Returns shared Light/Dark/System JS controller with a surface-specific chart refresh hook."""
    return f"""    const THEME_STORAGE_KEY = 'ph-theme';
    const VALID_THEMES = new Set(['light', 'dark', 'system']);
    const themeMediaQuery = window.matchMedia
      ? window.matchMedia('(prefers-color-scheme: dark)')
      : null;

    let themePreference = 'system';
    let themeButtons = [];

    function normalizeTheme(pref) {{
      return VALID_THEMES.has(pref) ? pref : 'system';
    }}

    function readStoredTheme() {{
      try {{
        return normalizeTheme(localStorage.getItem(THEME_STORAGE_KEY));
      }} catch (_) {{}}
      return 'system';
    }}

    function resolveIsDark(pref) {{
      if (pref === 'dark') return true;
      if (pref === 'light') return false;
      return Boolean(themeMediaQuery && themeMediaQuery.matches);
    }}

    function applyTheme(pref, {{ persist = true }} = {{}}) {{
      const nextPref = normalizeTheme(pref);
      themePreference = nextPref;
      if (persist) {{
        try {{
          localStorage.setItem(THEME_STORAGE_KEY, nextPref);
        }} catch (_) {{}}
      }}
      const isDark = resolveIsDark(nextPref);
      document.documentElement.classList.toggle('dark', isDark);
      document.documentElement.classList.toggle('light', !isDark);
      themeButtons.forEach(btn => {{
        const isActive = btn.dataset.theme === nextPref;
        btn.setAttribute('aria-pressed', String(isActive));
        btn.classList.toggle('active', isActive);
      }});
      {on_change_expr};
    }}

    function initThemeControls() {{
      themeButtons = Array.from(document.querySelectorAll('#themeSelector .theme-selector-btn[data-theme]'));
      themeButtons.forEach(btn => {{
        btn.addEventListener('click', () => applyTheme(btn.dataset.theme, {{ persist: true }}));
      }});
      if (themeMediaQuery) {{
        const onSystemThemeChange = () => {{
          if (themePreference === 'system') applyTheme('system', {{ persist: false }});
        }};
        if (typeof themeMediaQuery.addEventListener === 'function') {{
          themeMediaQuery.addEventListener('change', onSystemThemeChange);
        }} else if (typeof themeMediaQuery.addListener === 'function') {{
          themeMediaQuery.addListener(onSystemThemeChange);
        }}
      }}
      applyTheme(readStoredTheme(), {{ persist: false }});
    }}"""
