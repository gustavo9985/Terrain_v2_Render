"""
LTE - 5G KML + Terrain Generator & Antenna Downtilt Calculator
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
• Vista unica sin tabs
• Perfil de terreno real (OpenTopoData SRTM/ASTER)
• Altitud de sitio incluida en calculos de haz
• Mapa satellite con sectores dibujados
• Inputs de alta precision para lat/lon (hasta 10 decimales)
• Exportacion KML compatible con Google Earth
"""

import dash
from dash import dcc, html, Input, Output, State
from flask import request as flask_request, jsonify
import dash_bootstrap_components as dbc
import plotly.graph_objects as go
import numpy as np
import math
import requests
import io
import base64
from datetime import datetime
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib import colors as rl_colors
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT

# ─────────────────────────────────────────────────────────────
# APP INIT
# ─────────────────────────────────────────────────────────────
app = dash.Dash(
    __name__,
    external_stylesheets=[
        dbc.themes.DARKLY,
        "https://cdnjs.cloudflare.com/ajax/libs/font-awesome/5.15.4/css/all.min.css"
    ],
    suppress_callback_exceptions=True
)
app.title = "LTE-5G KML + Terrain Generator"

@app.server.route('/generate-pdf', methods=['POST'])
def generate_pdf_endpoint():
    """Receive chart images + analysis data, return PDF binary."""
    from flask import make_response
    payload = flask_request.get_json(force=True) or {}
    imgs    = payload.get('images', {})
    store   = payload.get('store')
    ints_raw  = payload.get('intersections', {})
    elevs_raw = payload.get('elevations', [])

    if not store:
        return jsonify({'error': 'no store data'}), 400

    def b64_to_bytes(dataurl):
        if not dataurl: return None
        try:
            _, data = dataurl.split(',', 1)
            return base64.b64decode(data)
        except Exception:
            return None

    ints = {k: tuple(v) for k, v in ints_raw.items()} if ints_raw else {}
    pdf_bytes = generate_pdf_report(
        store, ints, elevs_raw,
        lobe_png    = b64_to_bytes(imgs.get('lobe')),
        terrain_png = b64_to_bytes(imgs.get('terrain')),
        map_png     = b64_to_bytes(imgs.get('map')),
    )
    fname = (f"report_{store.get('lat',0):.4f}_{store.get('lon',0):.4f}"
             f"_az{store.get('azimuth',0):.0f}.pdf")
    resp = make_response(pdf_bytes)
    resp.headers['Content-Type']        = 'application/pdf'
    resp.headers['Content-Disposition'] = f'attachment; filename="{fname}"'
    return resp


# Custom HTML: inject JS that intercepts PDF button, captures charts, posts to Flask
app.index_string = '''
<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <title>{%title%}</title>
        {%favicon%}
        {%css%}
    </head>
    <body>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
        <script>
        (function() {
            // ── PDF export: capture charts → POST all data → download PDF directly ──
            function getStore(storeId) {
                try {
                    var el = document.getElementById(storeId);
                    if (!el) return null;
                    // Dash stores data in a script tag inside the element
                    var script = el.querySelector('script[type="application/json"]');
                    if (script) return JSON.parse(script.textContent);
                    // Fallback: look for _dash-store data attribute pattern
                    return null;
                } catch(e) { return null; }
            }

            function captureChart(id) {
                return new Promise(function(resolve) {
                    var container = document.getElementById(id);
                    var gd = container && (container.querySelector('.js-plotly-plot') || container);
                    if (!gd || !gd._fullLayout) { resolve(null); return; }
                    Plotly.toImage(gd, {format:'png', width:1400, height:520, scale:2})
                        .then(function(url) { resolve(url); })
                        .catch(function() { resolve(null); });
                });
            }

            function readDashStore(storeId) {
                // Read value from Dash hidden store component
                // Dash stores are in a hidden div; we read window._dashprivate_layout tree
                try {
                    var stores = window._dashStoreCache || {};
                    return stores[storeId] || null;
                } catch(e) { return null; }
            }

            // Intercept Dash store updates to cache them locally
            window._dashStoreCache = {};
            var _origFetch = window.fetch;
            window.fetch = function(url, opts) {
                var p = _origFetch.apply(this, arguments);
                if (url && url.toString().indexOf('_dash-update-component') !== -1) {
                    p.then(function(resp) {
                        return resp.clone().json().then(function(data) {
                            try {
                                var multi = data.multi ? data.response : {response: data.response};
                                var resp_obj = data.response || {};
                                Object.keys(resp_obj).forEach(function(key) {
                                    var storeIds = ['analysis-store','intersections-store','elevations-store'];
                                    storeIds.forEach(function(sid) {
                                        if (resp_obj[sid] && resp_obj[sid].data !== undefined) {
                                            window._dashStoreCache[sid] = resp_obj[sid].data;
                                        }
                                    });
                                });
                            } catch(e) {}
                        });
                    }).catch(function(){});
                }
                return p;
            };

            function hookPdfButton() {
                var btn = document.getElementById('download-pdf-btn');
                if (!btn) { setTimeout(hookPdfButton, 600); return; }
                btn.addEventListener('click', function(e) {
                    e.preventDefault();
                    e.stopPropagation();
                    btn.disabled = true;
                    btn.textContent = 'Generando PDF...';

                    Promise.all([
                        captureChart('lobe-chart'),
                        captureChart('terrain-profile-chart'),
                        captureChart('coverage-map')
                    ]).then(function(imgs) {
                        var payload = {
                            images: { lobe: imgs[0], terrain: imgs[1], map: imgs[2] },
                            store:          window._dashStoreCache['analysis-store']      || null,
                            intersections:  window._dashStoreCache['intersections-store'] || {},
                            elevations:     window._dashStoreCache['elevations-store']    || []
                        };
                        return fetch('/generate-pdf', {
                            method: 'POST',
                            headers: {'Content-Type': 'application/json'},
                            body: JSON.stringify(payload)
                        });
                    }).then(function(resp) {
                        if (!resp.ok) throw new Error('PDF generation failed: ' + resp.status);
                        return resp.blob();
                    }).then(function(blob) {
                        var url  = URL.createObjectURL(blob);
                        var a    = document.createElement('a');
                        a.href   = url;
                        a.download = 'coverage_report.pdf';
                        document.body.appendChild(a);
                        a.click();
                        document.body.removeChild(a);
                        URL.revokeObjectURL(url);
                        btn.disabled = false;
                        btn.innerHTML = '<i class="fas fa-file-pdf me-2"></i>Exportar PDF';
                    }).catch(function(err) {
                        alert('Error generando PDF: ' + err.message);
                        btn.disabled = false;
                        btn.innerHTML = '<i class="fas fa-file-pdf me-2"></i>Exportar PDF';
                    });
                }, true);
            }
            document.addEventListener('DOMContentLoaded', hookPdfButton);
        })();
        </script>
    </body>
</html>
'''

# ─────────────────────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────────────────────
EARTH_RADIUS = 6371000.0
D2R = math.pi / 180.0
R2D = 180.0 / math.pi

C = {
    'upper':   '#e74c3c',
    'central': '#f39c12',
    'lower':   '#00bc8c',
    'antenna': '#3498db',
    'terrain': '#7f8c8d',
}


# ─────────────────────────────────────────────────────────────
# GEOMETRY HELPERS
# ─────────────────────────────────────────────────────────────

def destination_point(lat, lon, bearing_deg, distance_m):
    lat_r = lat * D2R
    lon_r = lon * D2R
    b_r   = bearing_deg * D2R
    d_r   = distance_m / EARTH_RADIUS
    lat2  = math.asin(
        math.sin(lat_r) * math.cos(d_r) +
        math.cos(lat_r) * math.sin(d_r) * math.cos(b_r)
    )
    lon2  = lon_r + math.atan2(
        math.sin(b_r) * math.sin(d_r) * math.cos(lat_r),
        math.cos(d_r) - math.sin(lat_r) * math.sin(lat2)
    )
    return lat2 * R2D, lon2 * R2D


def sector_polygon(lat, lon, azimuth, distance_m, h_bw=65, n_pts=40):
    half = h_bw / 2.0
    pts_lat = [lat]
    pts_lon = [lon]
    for off in np.linspace(-half, half, n_pts):
        la, lo = destination_point(lat, lon, (azimuth + off) % 360, distance_m)
        pts_lat.append(la)
        pts_lon.append(lo)
    pts_lat.append(lat)
    pts_lon.append(lon)
    return pts_lat, pts_lon


def hex_to_rgba(hex_color, alpha=0.3):
    h = hex_color.lstrip('#')
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f'rgba({r},{g},{b},{alpha})'


def parse_coord(val):
    if val is None:
        return None
    try:
        return float(str(val).strip())
    except (ValueError, TypeError):
        return None


# ─────────────────────────────────────────────────────────────
# ELEVATION / TERRAIN (OpenTopoData)
# ─────────────────────────────────────────────────────────────

def get_site_elevation(lat, lon, dataset='srtm90m'):
    try:
        url = f"https://api.opentopodata.org/v1/{dataset}?locations={lat:.8f},{lon:.8f}"
        r = requests.get(url, timeout=15)
        if r.status_code == 200:
            val = r.json()['results'][0]['elevation']
            return float(val) if val is not None else 0.0
    except Exception:
        pass
    return 0.0


def get_terrain_profile(lat, lon, azimuth, total_m, n_samples, dataset='srtm90m'):
    distances = np.linspace(0, total_m, n_samples)
    lats, lons = [], []
    for d in distances:
        la, lo = destination_point(lat, lon, azimuth, float(d))
        lats.append(la)
        lons.append(lo)

    elevations = []
    batch_size = 100
    for start in range(0, n_samples, batch_size):
        bl = lats[start:start + batch_size]
        bo = lons[start:start + batch_size]
        locs = '|'.join([f"{la:.8f},{lo:.8f}" for la, lo in zip(bl, bo)])
        url = f"https://api.opentopodata.org/v1/{dataset}?locations={locs}"
        try:
            r = requests.get(url, timeout=30)
            if r.status_code == 200:
                for p in r.json()['results']:
                    elevations.append(float(p['elevation']) if p['elevation'] is not None else 0.0)
            else:
                elevations.extend([0.0] * len(bl))
        except Exception:
            elevations.extend([0.0] * len(bl))

    return distances, lats, lons, elevations


# ─────────────────────────────────────────────────────────────
# LOBE CALCULATIONS
# ─────────────────────────────────────────────────────────────

def lobe_theoretical_distances(tilt_deg, height_agl_m, vbeam_deg):
    half = vbeam_deg / 2.0
    result = {}
    for name, offset in [('upper', -half), ('central', 0.0), ('lower', half)]:
        angle_rad = (tilt_deg + offset) * D2R
        if angle_rad > 1e-6:
            result[name] = height_agl_m / math.tan(angle_rad)
        else:
            result[name] = float('inf')
    return result


def beam_ground_intersections(distances, elevations, site_elev_m,
                               ant_agl_m, tilt_deg, vbeam_deg):
    ant_abs = site_elev_m + ant_agl_m
    half    = vbeam_deg / 2.0
    result  = {}

    for name, offset in [('upper', -half), ('central', 0.0), ('lower', half)]:
        angle_rad = (tilt_deg + offset) * D2R
        found_d = found_e = None

        for d, elev in zip(distances, elevations):
            if d == 0:
                continue
            beam_h = ant_abs - d * math.tan(angle_rad)
            if elev >= beam_h:
                found_d = d
                found_e = elev
                break

        if found_d is None:
            if angle_rad > 1e-6:
                last_e = elevations[-1] if elevations else site_elev_m
                found_d = (ant_abs - last_e) / math.tan(angle_rad)
            else:
                found_d = float(distances[-1])
            found_e = elevations[-1] if elevations else site_elev_m

        result[name] = (found_d, found_e)

    return result


# ─────────────────────────────────────────────────────────────
# KML EXPORT
# ─────────────────────────────────────────────────────────────

def generate_kml(lat, lon, azimuth, lobes_dist, ant_agl, tilt, vbeam, site_elev, h_bw=65):
    kml_colors = {'upper': 'ff0000e7', 'central': 'ff00a5f3', 'lower': 'ff00bc8c'}
    lobe_labels = {'upper': 'Lobulo Superior', 'central': 'Lobulo Central', 'lower': 'Lobulo Inferior'}
    placemarks = []

    placemarks.append(f"""  <Placemark>
    <name>Antena</name>
    <description>Tilt:{tilt}deg AGL:{ant_agl}m VBeam:{vbeam}deg Elev:{site_elev:.1f}m</description>
    <Style><IconStyle><color>ffbc3d00</color><scale>1.3</scale>
      <Icon><href>http://maps.google.com/mapfiles/kml/shapes/antenna.png</href></Icon>
    </IconStyle></Style>
    <Point><coordinates>{lon:.8f},{lat:.8f},{site_elev + ant_agl}</coordinates></Point>
  </Placemark>""")

    for lobe_name, dist in lobes_dist.items():
        if dist <= 0 or dist == float('inf'):
            continue
        p_lats, p_lons = sector_polygon(lat, lon, azimuth, dist, h_bw)
        coords = ' '.join([f"{lo:.8f},{la:.8f},0" for la, lo in zip(p_lats, p_lons)])
        c = kml_colors.get(lobe_name, 'ffffffff')
        placemarks.append(f"""  <Placemark>
    <name>{lobe_labels[lobe_name]} ({dist:.0f}m)</name>
    <Style>
      <LineStyle><color>{c}</color><width>2</width></LineStyle>
      <PolyStyle><color>55{c[2:]}</color></PolyStyle>
    </Style>
    <Polygon><outerBoundaryIs><LinearRing>
      <coordinates>{coords}</coordinates>
    </LinearRing></outerBoundaryIs></Polygon>
  </Placemark>""")

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
<Document>
  <name>LTE-5G Sector {ts}</name>
  <description>Tilt:{tilt}deg AGL:{ant_agl}m VBeam:{vbeam}deg Az:{azimuth}deg SiteElev:{site_elev:.1f}m</description>
{''.join(placemarks)}
</Document>
</kml>"""


# ─────────────────────────────────────────────────────────────
# PDF REPORT GENERATOR  (comprehensive export)
# ─────────────────────────────────────────────────────────────

def fig_to_image_bytes(fig, width=800, height=400):
    """Convert a plotly figure to PNG bytes for embedding in PDF."""
    try:
        import plotly.io as pio
        return pio.to_image(fig, format='png', width=width, height=height, scale=2)
    except Exception:
        return None


def generate_pdf_report(store, intersections_data, elevations_data,
                        lobe_png=None, terrain_png=None, map_png=None):
    from reportlab.platypus import Image as RLImage, KeepTogether, PageBreak
    from reportlab.lib.units import cm
    import io as _io

    buf = _io.BytesIO()
    PW, PH = landscape(A4)
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(A4),
        leftMargin=1.8*cm, rightMargin=1.8*cm,
        topMargin=1.5*cm, bottomMargin=1.5*cm
    )

    # ── Styles ──────────────────────────────────────────────
    BLU   = rl_colors.HexColor('#2980b9')
    GRN   = rl_colors.HexColor('#16a085')
    DARK  = rl_colors.HexColor('#1a252f')
    LGRAY = rl_colors.HexColor('#ecf0f1')
    MID   = rl_colors.HexColor('#bdc3c7')
    RED   = rl_colors.HexColor('#e74c3c')
    ORG   = rl_colors.HexColor('#f39c12')
    TEAL  = rl_colors.HexColor('#00bc8c')

    h1 = ParagraphStyle('h1', fontSize=18, fontName='Helvetica-Bold',
                         textColor=BLU, spaceAfter=2, leading=22)
    h2 = ParagraphStyle('h2', fontSize=10, fontName='Helvetica-Bold',
                         textColor=GRN, spaceAfter=3, spaceBefore=10,
                         borderPad=2)
    h3 = ParagraphStyle('h3', fontSize=8, fontName='Helvetica-Bold',
                         textColor=DARK, spaceAfter=2, spaceBefore=4)
    normal = ParagraphStyle('normal', fontSize=8, fontName='Helvetica',
                             textColor=rl_colors.HexColor('#2c3e50'), leading=11)
    small  = ParagraphStyle('small',  fontSize=7, fontName='Helvetica',
                             textColor=rl_colors.HexColor('#7f8c8d'), leading=9)
    note   = ParagraphStyle('note',   fontSize=7, fontName='Helvetica-Oblique',
                             textColor=rl_colors.HexColor('#95a5a6'), leading=9)

    def hr(): return HRFlowable(width='100%', thickness=0.5, color=MID, spaceAfter=4, spaceBefore=4)
    def hr_blue(): return HRFlowable(width='100%', thickness=1.5, color=BLU, spaceAfter=6, spaceBefore=2)

    def styled_table(data, col_widths, header_color=DARK, alt=True):
        t = Table(data, colWidths=col_widths)
        style = [
            ('BACKGROUND',    (0,0), (-1,0),  header_color),
            ('TEXTCOLOR',     (0,0), (-1,0),  rl_colors.white),
            ('FONTNAME',      (0,0), (-1,0),  'Helvetica-Bold'),
            ('FONTSIZE',      (0,0), (-1,-1), 7.5),
            ('FONTNAME',      (0,1), (-1,-1), 'Helvetica'),
            ('GRID',          (0,0), (-1,-1), 0.35, MID),
            ('LEFTPADDING',   (0,0), (-1,-1), 5),
            ('RIGHTPADDING',  (0,0), (-1,-1), 5),
            ('TOPPADDING',    (0,0), (-1,-1), 3),
            ('BOTTOMPADDING', (0,0), (-1,-1), 3),
            ('VALIGN',        (0,0), (-1,-1), 'MIDDLE'),
        ]
        if alt:
            for i in range(1, len(data)):
                bg = rl_colors.HexColor('#f5f8fa') if i % 2 == 0 else rl_colors.white
                style.append(('BACKGROUND', (0,i), (-1,i), bg))
        t.setStyle(TableStyle(style))
        return t

    # ── Helpers ─────────────────────────────────────────────
    def fmt_d(v):
        if v is None: return '—'
        try:
            fv = float(v)
            return 'infinito' if fv < 0 or fv > 1e8 else f"{fv:.1f} m"
        except: return str(v)

    lat       = store.get('lat', 0)
    lon       = store.get('lon', 0)
    azimuth   = store.get('azimuth', 0)
    site_elev = store.get('site_elev', 0)
    ant_agl   = store.get('ant_agl', 0)
    ant_msl   = site_elev + ant_agl
    tilt      = store.get('tilt', 0)
    vbeam     = store.get('vbeam', 0)
    h_bw      = store.get('h_bw', 65)
    dataset   = store.get('dataset', '—')
    lobes     = store.get('lobes', {})
    ts        = datetime.now().strftime('%Y-%m-%d  %H:%M:%S')

    ints = intersections_data or {}
    elevs = elevations_data or []

    story = []

    # ══════════════════════════════════════════════════════════
    # PAGE 1 — Cover + Parameters
    # ══════════════════════════════════════════════════════════
    story.append(Paragraph('LTE-5G Antenna Coverage Report', h1))
    story.append(Paragraph(
        f'Reporte de analisis de cobertura y relieve de terreno  |  Generado: {ts}', small))
    story.append(hr_blue())

    # ── Section 1: Parametros de entrada ────────────────────
    story.append(Paragraph('1. PARAMETROS DE ENTRADA (resumen de lo ingresado)', h2))

    CW4 = [4.8*cm, 3.8*cm, 4.8*cm, 3.8*cm]
    data_input = [
        ['Parametro', 'Valor ingresado', 'Parametro', 'Valor ingresado'],
        ['Latitud',              f"{lat:.8f} °",       'Longitud',            f"{lon:.8f} °"],
        ['Azimut',               f"{azimuth:.1f} °",   'Dataset elevacion',   dataset],
        ['Tilt mecanico',        f"{tilt:.1f} °",      'Vertical Beamwidth',  f"{vbeam:.1f} °"],
        ['Altura antena AGL',    f"{ant_agl:.1f} m",   'Ancho haz horizontal',f"{h_bw:.0f} °"],
        ['Modo perfil',          store.get('profile_mode','manual').capitalize(),
         'Longitud perfil',      f"{store.get('profile_m', 0):.0f} m"],
        ['Muestras perfil',      str(store.get('n_samples', 100)),
         'Modo calculo',         store.get('calc_mode','distance').capitalize()],
    ]
    story.append(styled_table(data_input, CW4))
    story.append(Spacer(1, 6))

    # ── Section 2: Resultados del sitio ─────────────────────
    story.append(Paragraph('2. RESULTADOS DEL SITIO', h2))

    data_site = [
        ['Parametro', 'Valor calculado', 'Parametro', 'Valor calculado'],
        ['Elevacion del sitio (MSL)',  f"{site_elev:.2f} m",
         'Altura antena AGL',          f"{ant_agl:.2f} m"],
        ['Altura antena MSL',          f"{ant_msl:.2f} m",
         'Fuente elevacion',           f"OpenTopoData / {dataset}"],
        ['Coordenada antena',          f"{lat:.8f} N",
         'Coordenada antena',          f"{lon:.8f} E"],
    ]
    story.append(styled_table(data_site, CW4))
    story.append(Spacer(1, 6))

    # ── Section 3: Lobulos teoricos ──────────────────────────
    story.append(Paragraph('3. LOBULOS DE RADIACION — Distancias teoricas (terreno plano)', h2))
    story.append(Paragraph(
        'Las distancias teoricas se calculan asumiendo terreno plano desde la base de la antena. '        'Son la referencia geometrica pura sin considerar el relieve real.', note))
    story.append(Spacer(1, 3))

    CW_lobe = [5*cm, 4*cm, 2.5*cm, 4*cm, 4*cm]
    data_lobes = [
        ['Lobulo', 'Angulo total', 'Color', 'Distancia teorica', 'Formula'],
        ['Superior (Upper)',
         f"{tilt - vbeam/2:.1f} °",
         'Rojo',
         fmt_d(lobes.get('upper', -1)),
         f"h / tan({tilt - vbeam/2:.1f}°)"],
        ['Central',
         f"{tilt:.1f} °",
         'Naranja',
         fmt_d(lobes.get('central', -1)),
         f"h / tan({tilt:.1f}°)"],
        ['Inferior (Lower)',
         f"{tilt + vbeam/2:.1f} °",
         'Verde',
         fmt_d(lobes.get('lower', -1)),
         f"h / tan({tilt + vbeam/2:.1f}°)"],
    ]
    story.append(styled_table(data_lobes, CW_lobe))
    story.append(Spacer(1, 6))

    # ── Section 4: Intersecciones reales con terreno ────────
    story.append(Paragraph('4. INTERSECCION REAL DEL HAZ CON EL TERRENO', h2))
    story.append(Paragraph(
        'La interseccion real se calcula verificando punto a punto donde el rayo del haz toca '        'el perfil de elevacion real obtenido de OpenTopoData. Difiere de la distancia teorica '        'en presencia de colinas, valles o cambios de altitud.', note))
    story.append(Spacer(1, 3))

    CW_int = [4*cm, 3.5*cm, 4*cm, 4*cm, 4*cm]
    data_int = [
        ['Lobulo', 'Dist. teorica', 'Dist. real (interseccion)', 'Elev. interseccion MSL', 'Diferencia'],
    ]
    for lobe_key, lobe_label in [('upper','Superior'),('central','Central'),('lower','Inferior')]:
        d_teo  = lobes.get(lobe_key, -1)
        d_real = ints.get(lobe_key, [0, 0])[0] if ints.get(lobe_key) else 0
        e_real = ints.get(lobe_key, [0, 0])[1] if ints.get(lobe_key) else 0
        try:
            diff   = float(d_real) - float(d_teo) if d_teo > 0 else 0
            diff_s = f"+{diff:.1f} m" if diff >= 0 else f"{diff:.1f} m"
        except: diff_s = '—'
        data_int.append([
            lobe_label,
            fmt_d(d_teo),
            fmt_d(d_real),
            f"{float(e_real):.1f} m MSL" if e_real else '—',
            diff_s,
        ])
    story.append(styled_table(data_int, CW_int))
    story.append(Spacer(1, 6))

    # ── Section 5: Resumen del relieve ───────────────────────
    if elevs:
        story.append(Paragraph('5. RESUMEN DEL PERFIL DE RELIEVE', h2))
        e_min  = min(elevs)
        e_max  = max(elevs)
        e_ini  = elevs[0]
        e_fin  = elevs[-1]
        e_rng  = e_max - e_min
        e_avg  = sum(elevs) / len(elevs)
        prof_m = store.get('profile_m', 0)

        CW_t = [5*cm, 4*cm, 5*cm, 4*cm]
        data_terr = [
            ['Metrica', 'Valor', 'Metrica', 'Valor'],
            ['Elevacion inicial',     f"{e_ini:.1f} m MSL",   'Elevacion final',      f"{e_fin:.1f} m MSL"],
            ['Elevacion minima',      f"{e_min:.1f} m MSL",   'Elevacion maxima',     f"{e_max:.1f} m MSL"],
            ['Rango de elevacion',    f"{e_rng:.1f} m",        'Elevacion promedio',   f"{e_avg:.1f} m MSL"],
            ['Longitud del perfil',   f"{prof_m:.0f} m",       'Numero de muestras',  str(len(elevs))],
            ['Dataset utilizado',     dataset,                  'Fuente',              'api.opentopodata.org'],
        ]
        story.append(styled_table(data_terr, CW_t))
        story.append(Spacer(1, 6))

        # Elevation profile mini-table (every N points)
        step = max(1, len(elevs) // 20)
        story.append(Paragraph('Muestra del perfil de elevacion (cada ~' + str(step) + ' puntos):', h3))
        prof_rows = [['Dist (m)', 'Elev (m MSL)', 'Dist (m)', 'Elev (m MSL)',
                       'Dist (m)', 'Elev (m MSL)', 'Dist (m)', 'Elev (m MSL)']]
        sample_pts = list(range(0, len(elevs), step))
        distances_approx = [i * prof_m / max(len(elevs)-1,1) for i in range(len(elevs))]
        row = []
        for idx in sample_pts:
            row.append(f"{distances_approx[idx]:.0f}")
            row.append(f"{elevs[idx]:.1f}")
            if len(row) == 8:
                prof_rows.append(row)
                row = []
        if row:
            while len(row) < 8: row.append('—')
            prof_rows.append(row)
        CW_prof = [2.2*cm]*8
        story.append(styled_table(prof_rows, CW_prof, header_color=rl_colors.HexColor('#2c3e50')))

    # ══════════════════════════════════════════════════════════
    # PAGE 2 — Charts
    # ══════════════════════════════════════════════════════════
    story.append(PageBreak())
    story.append(Paragraph('6. GRAFICAS DEL ANALISIS', h2))
    story.append(hr_blue())

    CHART_W = PW - 3.6*cm   # full usable width

    def embed_png(png_bytes, title, width=CHART_W, height=6*cm):
        """Embed a raw PNG bytes object captured from the browser."""
        if not png_bytes:
            return [Paragraph(f'— {title}: imagen no capturada —', note), Spacer(1,4)]
        try:
            img_buf = _io.BytesIO(png_bytes)
            img = RLImage(img_buf, width=width, height=height)
            return [Paragraph(title, h3), img, Spacer(1, 8)]
        except Exception as e:
            return [Paragraph(f'— {title}: error al insertar imagen ({e}) —', note), Spacer(1,4)]

    # ── Satellite map (full width) ───────────────────────
    story += embed_png(map_png,
        'Mapa satellite de cobertura — sectores sobre imagen ESRI',
        width=CHART_W, height=7*cm)

    # ── Lobe projection ──────────────────────────────────
    story += embed_png(lobe_png,
        'Proyeccion de lobulos — Vista lateral (distancia vs altura AGL)',
        width=CHART_W, height=6*cm)

    # ── Terrain profile ───────────────────────────────────
    story += embed_png(terrain_png,
        'Perfil de relieve e interseccion real del haz con terreno (elevacion MSL)',
        width=CHART_W, height=7*cm)

    # ── Notes / footer ───────────────────────────────────────
    story.append(hr())
    story.append(Paragraph(
        'NOTAS TECNICAS: Las distancias de interseccion con terreno son aproximadas y dependen '        'de la resolucion del dataset (SRTM 90m ~ 90m/pixel, SRTM 30m ~ 30m/pixel). '        'El tilt mostrado es mecanico; el tilt electrico no se considera en este calculo. '        'La cobertura real depende de factores adicionales: potencia, ganancia, path loss, '        'obstrucciones locales y condiciones de propagacion. '        'Datos de elevacion: api.opentopodata.org', note))

    def draw_watermark(canvas, doc):
        """Draw 'by Gustavo Muñoz' watermark in the top-left corner of every page."""
        canvas.saveState()
        canvas.setFont('Helvetica-Oblique', 8)
        canvas.setFillColor(rl_colors.HexColor('#2980b9'))
        canvas.setFillAlpha(0.75)
        canvas.drawString(doc.leftMargin, PH - doc.topMargin + 6, 'by Gustavo Muñoz')
        canvas.restoreState()

    doc.build(story, onFirstPage=draw_watermark, onLaterPages=draw_watermark)
    buf.seek(0)
    return buf.read()


# ─────────────────────────────────────────────────────────────
# STYLES
# ─────────────────────────────────────────────────────────────

LABEL_S  = {'fontSize': '0.75rem', 'color': '#adb5bd', 'marginBottom': '2px'}
INPUT_S  = {'fontSize': '0.82rem', 'backgroundColor': '#1a1a2e',
            'color': '#e0e0e0', 'border': '1px solid #444', 'borderRadius': '4px'}
SEC_HEAD = {'fontSize': '0.68rem', 'fontWeight': '700', 'letterSpacing': '1.2px',
            'color': '#3498db', 'textTransform': 'uppercase',
            'marginBottom': '5px', 'marginTop': '8px'}


def lbl(label, component):
    return html.Div([html.Div(label, style=LABEL_S), component], className="mb-2")


# ─────────────────────────────────────────────────────────────
# LAYOUT
# ─────────────────────────────────────────────────────────────

app.layout = dbc.Container([

    # ── Header ──────────────────────────────────────────────
    dbc.Row([dbc.Col(html.Div([
        html.Div(
            "by Gustavo Muñoz",
            style={
                'fontSize': '0.65rem', 'color': '#3498db', 'fontStyle': 'italic',
                'fontWeight': '600', 'letterSpacing': '0.5px',
                'opacity': '0.80', 'lineHeight': '1',
                'marginBottom': '1px',
            }
        ),
        html.Div([
            html.Span([html.I(className="fas fa-broadcast-tower me-2",
                              style={'color': '#3498db'}),
                       "LTE-5G  KML + Terrain Generator"],
                      style={'fontSize': '1.1rem', 'fontWeight': '700', 'color': '#e0e0e0'}),
            html.Span("  Antenna Downtilt & Coverage Analysis — Vista unica con terreno real",
                      style={'fontSize': '0.78rem', 'color': '#666'}),
        ]),
    ], className="py-2"))],
    style={'borderBottom': '1px solid #2a2a2a', 'marginBottom': '8px'}),

    # ── Three-column layout ──────────────────────────────────
    dbc.Row([

        # ════ LEFT SIDEBAR ════════════════════════════════
        dbc.Col([
            html.Div("COBERTURA", style=SEC_HEAD),
            lbl("Modo de calculo",
                dbc.RadioItems(id='calc-mode',
                    options=[{'label': ' Distancia', 'value': 'distance'},
                             {'label': ' Tilt',      'value': 'tilt'}],
                    value='distance', inline=True,
                    inputStyle={'marginRight': '3px'},
                    labelStyle={'marginRight': '10px', 'fontSize': '0.78rem'})
            ),
            lbl("Tilt (°)",
                dbc.Input(id='tilt-input', type='number', value=9, min=0, max=20, step=0.1,
                          style=INPUT_S)),
            lbl("Altura antena AGL (m)",
                dbc.Input(id='antenna-height', type='number', value=45, min=1, max=500, step=0.5,
                          style=INPUT_S)),
            lbl("Vertical Beam (°)",
                dbc.Input(id='vertical-beam', type='number', value=9, min=1, max=30, step=0.5,
                          style=INPUT_S)),
            lbl("Ancho haz horizontal (°)",
                dbc.Input(id='h-beamwidth', type='number', value=65, min=10, max=120, step=5,
                          style=INPUT_S)),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '8px 0'}),
            html.Div("RELIEVE", style=SEC_HEAD),

            lbl("Dataset de elevacion",
                dbc.Select(id='terrain-dataset',
                    options=[
                        {'label': 'SRTM 90m (global)', 'value': 'srtm90m'},
                        {'label': 'SRTM 30m (global)', 'value': 'srtm30m'},
                        {'label': 'ASTER 30m',         'value': 'aster30m'},
                        {'label': 'ETOPO1 (marino)',    'value': 'etopo1'},
                    ],
                    value='srtm90m', style=INPUT_S)),

            lbl("Muestras del perfil",
                dbc.Input(id='terrain-samples', type='number', value=100,
                          min=20, max=500, step=10, style=INPUT_S)),

            lbl("Modo longitud",
                dbc.RadioItems(id='profile-mode',
                    options=[{'label': ' Auto', 'value': 'auto'},
                             {'label': ' Manual', 'value': 'manual'}],
                    value='manual', inline=True,
                    inputStyle={'marginRight': '3px'},
                    labelStyle={'marginRight': '10px', 'fontSize': '0.78rem'})),

            lbl("Longitud manual (m)",
                dbc.Input(id='manual-profile-length', type='number', value=5500,
                          min=200, max=50000, step=100, style=INPUT_S)),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '8px 0'}),
            html.Div("GEOLOCALIZACION", style=SEC_HEAD),

            lbl("Latitud (alta precision)",
                dbc.Input(id='lat-input', type='text', value='14.64821000',
                          placeholder='14.64821000',
                          style={**INPUT_S, 'fontFamily': 'monospace'})),
            lbl("Longitud (alta precision)",
                dbc.Input(id='lon-input', type='text', value='-90.58095000',
                          placeholder='-90.58095000',
                          style={**INPUT_S, 'fontFamily': 'monospace'})),
            lbl("Azimut (°)",
                dbc.Input(id='azimuth-input', type='number', value=45,
                          min=0, max=360, step=0.1, style=INPUT_S)),

            html.Div(id='site-elev-display',
                     children=html.Small("Elevacion sitio: —",
                                         style={'color': '#888', 'fontSize': '0.73rem'}),
                     className="mb-2"),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '8px 0'}),

            dbc.Button([html.I(className="fas fa-calculator me-2"), "Generar analisis"],
                       id='generate-btn', color="info", className="w-100 mb-2", size="sm"),
            dbc.Button([html.I(className="fas fa-download me-2"), "Descargar KML"],
                       id='download-kml-btn', color="success", outline=True,
                       className="w-100 mb-2", size="sm"),
            dbc.Button([html.I(className="fas fa-file-pdf me-2"), "Exportar PDF"],
                       id='download-pdf-btn', color="warning", outline=True,
                       className="w-100 mb-2", size="sm"),

            html.Hr(style={'borderColor': '#2a2a2a', 'margin': '8px 0'}),
            html.Div("HERRAMIENTA REGLA", style=SEC_HEAD),
            dbc.Button(
                [html.I(className="fas fa-ruler me-2"), "Activar Regla"],
                id='ruler-btn', color="secondary", outline=True,
                className="w-100 mb-2", size="sm"
            ),
            html.Small("Clic en mapa: 1er punto = origen, 2do = destino",
                       style={'color': '#666', 'fontSize': '0.68rem', 'display': 'block',
                              'marginBottom': '4px'}),
            html.Div(id='ruler-result',
                     style={'background': '#1a1a2e', 'borderRadius': '4px',
                            'padding': '6px 8px', 'fontSize': '0.75rem',
                            'border': '1px solid #333', 'minHeight': '48px'}),
            dcc.Download(id="download-kml"),
            dcc.Download(id="download-pdf"),
            dcc.Store(id='analysis-store'),
            dcc.Store(id='ruler-store'),
            dcc.Store(id='ruler-map-store'),
            dcc.Store(id='map-figure-store'),
            dcc.Store(id='intersections-store'),
            dcc.Store(id='elevations-store'),
            dcc.Store(id='chart-images-store'),
            html.Div(id='status-alert', className="mt-2"),

        ], width=2, style={'paddingRight': '6px', 'overflowY': 'auto', 'maxHeight': '96vh'}),

        # ════ CENTER — Map + Terrain ════════════════════════
        dbc.Col([
            html.Div("MAPA SATELLITE DE COBERTURA", style=SEC_HEAD),
            dcc.Graph(id='coverage-map',
                      style={'height': '48vh', 'borderRadius': '5px'},
                      config={'scrollZoom': True}),

            html.Div("PERFIL DE RELIEVE E INTERSECCION DE HAZ", style={**SEC_HEAD, 'marginTop': '10px'}),
            dcc.Graph(id='terrain-profile-chart',
                      style={'height': '42vh', 'borderRadius': '5px'},
                      config={'displayModeBar': True}),
        ], width=7, style={'paddingLeft': '4px', 'paddingRight': '4px'}),

        # ════ RIGHT — Lobe + Results ════════════════════════
        dbc.Col([
            html.Div("PROYECCION DE LOBULOS (VISTA LATERAL)", style=SEC_HEAD),
            dcc.Graph(id='lobe-chart',
                      style={'height': '44vh', 'borderRadius': '5px'},
                      config={'displayModeBar': False}),

            html.Div("RESULTADOS", style={**SEC_HEAD, 'marginTop': '10px'}),
            html.Div(id='results-cards',
                     style={'fontSize': '0.78rem', 'overflowY': 'auto', 'maxHeight': '44vh'}),
        ], width=3, style={'paddingLeft': '4px', 'overflowY': 'auto', 'maxHeight': '96vh'}),

    ], style={'marginLeft': 0, 'marginRight': 0}),

    dcc.Loading(id="loading-wrap", type="circle",
                children=html.Div(id="loading-output"),
                style={'position': 'fixed', 'top': '50%', 'left': '50%', 'zIndex': 9999}),

], fluid=True, style={'backgroundColor': '#0d0d0d', 'minHeight': '100vh', 'padding': '0 8px'})


# ─────────────────────────────────────────────────────────────
# MAIN ANALYSIS CALLBACK
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('map-figure-store',       'data'),   # base map figure
    Output('terrain-profile-chart', 'figure'),
    Output('lobe-chart',            'figure'),
    Output('results-cards',         'children'),
    Output('site-elev-display',     'children'),
    Output('analysis-store',        'data'),
    Output('status-alert',          'children'),
    Output('loading-output',        'children'),
    Output('intersections-store',   'data'),
    Output('elevations-store',      'data'),
    Input('generate-btn',           'n_clicks'),
    State('calc-mode',              'value'),
    State('tilt-input',             'value'),
    State('antenna-height',         'value'),
    State('vertical-beam',          'value'),
    State('h-beamwidth',            'value'),
    State('lat-input',              'value'),
    State('lon-input',              'value'),
    State('azimuth-input',          'value'),
    State('terrain-samples',        'value'),
    State('profile-mode',           'value'),
    State('manual-profile-length',  'value'),
    State('terrain-dataset',        'value'),
    prevent_initial_call=True
)
def run_analysis(n_clicks, calc_mode, tilt, ant_agl, vbeam, h_bw,
                 lat_raw, lon_raw, azimuth,
                 n_samples, profile_mode, manual_length, dataset):

    empty = go.Figure()
    empty.update_layout(template='plotly_dark',
                        paper_bgcolor='rgba(0,0,0,0)',
                        plot_bgcolor='rgba(0,0,0,0)')

    # ── Validate ─────────────────────────────────────────────
    lat = parse_coord(lat_raw)
    lon = parse_coord(lon_raw)
    missing = []
    if lat is None:     missing.append("Latitud")
    if lon is None:     missing.append("Longitud")
    if azimuth is None: missing.append("Azimut")
    if tilt is None:    missing.append("Tilt")
    if ant_agl is None: missing.append("Altura AGL")
    if vbeam is None:   missing.append("Vertical Beam")

    if missing:
        alert = dbc.Alert(
            [html.I(className="fas fa-exclamation-triangle me-2"),
             f"Campos faltantes: {', '.join(missing)}"],
            color="danger", dismissable=True, style={'fontSize': '0.78rem'}
        )
        return (empty, empty, empty, [], html.Small("—"),
                None, alert, None, None, None)

    tilt      = float(tilt)
    ant_agl   = float(ant_agl)
    vbeam     = float(vbeam)
    h_bw      = float(h_bw) if h_bw else 65.0
    azimuth   = float(azimuth)
    n_samples = int(n_samples) if n_samples else 100
    dataset   = dataset or 'srtm90m'

    # ── 1. Site elevation ─────────────────────────────────────
    site_elev = get_site_elevation(lat, lon, dataset)
    ant_abs   = site_elev + ant_agl

    # ── 2. Theoretical lobes ──────────────────────────────────
    lobes     = lobe_theoretical_distances(tilt, ant_agl, vbeam)
    d_upper   = lobes['upper']
    d_central = lobes['central']
    d_lower   = lobes['lower']
    finite    = [v for v in lobes.values() if v != float('inf')]

    # ── 3. Profile length ─────────────────────────────────────
    if profile_mode == 'auto':
        profile_m = max(finite + [500]) * 1.3
    else:
        profile_m = float(manual_length) if manual_length else 5500.0

    # ── 4. Terrain profile ────────────────────────────────────
    distances, lats_p, lons_p, elevations = get_terrain_profile(
        lat, lon, azimuth, profile_m, n_samples, dataset
    )

    # ── 5. Beam intersections ─────────────────────────────────
    intersections = beam_ground_intersections(
        distances, elevations, site_elev, ant_agl, tilt, vbeam
    )

    # ══════════════════════════════════════════════════════════
    # FIGURE 1 — Satellite map
    # ══════════════════════════════════════════════════════════
    fig_map = go.Figure()

    for lobe_name, dist, color, label in [
        ('upper',   d_upper,   C['upper'],   'Lobulo Superior'),
        ('central', d_central, C['central'], 'Lobulo Central'),
        ('lower',   d_lower,   C['lower'],   'Lobulo Inferior'),
    ]:
        d = dist if dist != float('inf') else profile_m
        p_lats, p_lons = sector_polygon(lat, lon, azimuth, d, h_bw)
        fig_map.add_trace(go.Scattermapbox(
            lat=p_lats, lon=p_lons,
            mode='lines', fill='toself',
            fillcolor=hex_to_rgba(color, 0.28),
            line=dict(color=color, width=2),
            name=label,
            hovertemplate=f"<b>{label}</b><br>Dist teorica: {d:.0f}m<extra></extra>"
        ))

    # Intersection points on map
    for lobe_name, (int_d, int_e) in intersections.items():
        color = C[lobe_name]
        lbl_s = {'upper': 'Superior', 'central': 'Central', 'lower': 'Inferior'}[lobe_name]
        il, io = destination_point(lat, lon, azimuth, int_d)
        fig_map.add_trace(go.Scattermapbox(
            lat=[il], lon=[io], mode='markers',
            marker=dict(size=10, color=color),
            name=f"Int.{lbl_s}",
            hovertemplate=f"<b>Int.{lbl_s}</b><br>Dist:{int_d:.1f}m<br>Elev:{int_e:.1f}m<extra></extra>"
        ))

    # Profile path
    fig_map.add_trace(go.Scattermapbox(
        lat=lats_p, lon=lons_p, mode='lines',
        line=dict(color='rgba(255,255,255,0.3)', width=1),
        name='Perfil', hoverinfo='skip'
    ))

    # Antenna
    fig_map.add_trace(go.Scattermapbox(
        lat=[lat], lon=[lon], mode='markers+text',
        marker=dict(size=14, color=C['antenna']),
        text=['Antena'], textposition='top right',
        name='Antena',
        hovertemplate=(f"<b>Antena</b><br>{lat:.8f}, {lon:.8f}<br>"
                       f"Elev:{site_elev:.1f}m MSL<br>AGL:{ant_agl}m<extra></extra>")
    ))

    fig_map.update_layout(
        mapbox=dict(
            style='white-bg',
            layers=[{
                'below': 'traces',
                'sourcetype': 'raster',
                'source': [
                    'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
                ],
            }],
            center=dict(lat=lat, lon=lon),
            zoom=12,
        ),
        margin=dict(l=0, r=0, t=0, b=0),
        template='plotly_dark',
        paper_bgcolor='#0d0d0d',
        legend=dict(orientation='h', y=0.01, x=0.01,
                    bgcolor='rgba(0,0,0,0.55)',
                    font=dict(size=9, color='#ccc')),
        uirevision='map'
    )

    # ══════════════════════════════════════════════════════════
    # FIGURE 2 — Terrain profile + beams
    # Y axis locked to terrain+antenna range, NOT from 0 MSL
    # Beams clipped to intersections so they don't dive below terrain
    # ══════════════════════════════════════════════════════════
    fig_terrain = go.Figure()

    elev_arr = list(elevations)
    elev_min = min(elev_arr)
    elev_max = max(elev_arr)

    # Adaptive baseline: just below lowest terrain point
    y_floor  = elev_min - max((elev_max - elev_min) * 0.10, ant_agl * 0.5, 15)

    # ── Terrain solid fill ──
    # Invisible lower boundary for fill
    fig_terrain.add_trace(go.Scatter(
        x=list(distances), y=[y_floor] * len(distances),
        mode='lines', line=dict(width=0), showlegend=False, hoverinfo='skip',
        fill=None
    ))
    # Terrain surface
    fig_terrain.add_trace(go.Scatter(
        x=list(distances), y=elev_arr,
        fill='tonexty',
        fillcolor='rgba(90,100,80,0.65)',
        line=dict(color='#a5b08a', width=2),
        name='Terreno',
        hovertemplate='Dist:%{x:.0f}m  Elev:%{y:.1f}m<extra>Terreno</extra>'
    ))

    # ── Beam rays (clipped at intersection with terrain) ──
    # Only draw beam from antenna to the intersection point, then stop.
    # This prevents the beam from visually "going underground".
    for lobe_name, color, label in [
        ('upper',   C['upper'],   'Haz Superior'),
        ('central', C['central'], 'Haz Central'),
        ('lower',   C['lower'],   'Haz Inferior'),
    ]:
        off         = {'upper': -vbeam/2, 'central': 0.0, 'lower': vbeam/2}[lobe_name]
        angle       = (tilt + off) * D2R
        int_d_lobe  = intersections[lobe_name][0]   # clipping distance

        # Build clipped x/y arrays
        clip_x, clip_y = [], []
        for d in distances:
            if d > int_d_lobe:
                break
            h = ant_abs - d * math.tan(angle)
            clip_x.append(d)
            clip_y.append(h)
        # Always include the exact intersection endpoint
        if clip_x and clip_x[-1] < int_d_lobe:
            clip_x.append(int_d_lobe)
            clip_y.append(ant_abs - int_d_lobe * math.tan(angle))

        fig_terrain.add_trace(go.Scatter(
            x=clip_x, y=clip_y, mode='lines',
            line=dict(color=color, width=2, dash='dash'),
            name=label,
            hovertemplate='Dist:%{x:.0f}m  Alt haz:%{y:.1f}m<extra>' + label + '</extra>'
        ))

    # ── Intersection markers ──
    for lobe_name, (int_d, int_e) in intersections.items():
        color = C[lobe_name]
        lbl_s = {'upper': 'Sup', 'central': 'Cen', 'lower': 'Inf'}[lobe_name]
        fig_terrain.add_trace(go.Scatter(
            x=[int_d], y=[int_e], mode='markers+text',
            marker=dict(size=12, color=color, symbol='x-open', line=dict(width=2.5)),
            text=[f'{lbl_s} {int_d:.0f}m'],
            textposition='top center',
            textfont=dict(size=8, color=color),
            showlegend=False,
            hovertemplate=f'Int.{lbl_s}: {int_d:.1f}m | Elev:{int_e:.1f}m MSL<extra></extra>'
        ))

    # ── Antenna mast (vertical line from terrain to antenna tip) ──
    fig_terrain.add_shape(
        type='line', x0=0, x1=0, y0=site_elev, y1=ant_abs,
        line=dict(color=C['antenna'], width=3)
    )
    fig_terrain.add_trace(go.Scatter(
        x=[0], y=[ant_abs],
        mode='markers+text',
        marker=dict(size=13, color=C['antenna'], symbol='triangle-up'),
        text=[f'Antena {ant_abs:.0f}m MSL'],
        textposition='top right',
        textfont=dict(size=8, color=C['antenna']),
        name='Antena',
        hovertemplate=(f'Elev sitio:{site_elev:.1f}m | AGL:{ant_agl}m | MSL:{ant_abs:.1f}m<extra></extra>')
    ))

    # ── Y axis: tightly fit to visible terrain + antenna, NOT from 0 ──
    # Collect only beam points that are above terrain level
    relevant_beam_y = []
    for lobe_name in ['upper', 'central', 'lower']:
        off   = {'upper': -vbeam/2, 'central': 0.0, 'lower': vbeam/2}[lobe_name]
        angle = (tilt + off) * D2R
        int_d_lobe = intersections[lobe_name][0]
        for d in distances:
            if d > int_d_lobe:
                break
            relevant_beam_y.append(ant_abs - d * math.tan(angle))

    all_y   = elev_arr + relevant_beam_y + [ant_abs, site_elev]
    y_lo    = min(all_y)
    y_hi    = max(all_y)
    y_span  = max(y_hi - y_lo, ant_agl * 2, 50)
    y_pad   = y_span * 0.15

    fig_terrain.update_layout(
        xaxis_title='Distancia desde la antena (m)',
        yaxis=dict(
            title='Elevacion (m MSL)',
            range=[y_lo - y_pad, y_hi + y_pad],
            autorange=False,
            tickformat='.0f',
        ),
        template='plotly_dark',
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(15,20,25,0.90)',
        legend=dict(orientation='h', y=-0.18, font=dict(size=9)),
        margin=dict(l=65, r=10, t=8, b=55),
        hovermode='x unified'
    )

    # ══════════════════════════════════════════════════════════
    # FIGURE 3 — Lobe side view (AGL)
    # ══════════════════════════════════════════════════════════
    fig_lobe = go.Figure()
    beam_half = vbeam / 2.0

    for lobe_name, color, label in [
        ('upper',   C['upper'],   'Superior'),
        ('central', C['central'], 'Central'),
        ('lower',   C['lower'],   'Inferior'),
    ]:
        dist = lobes[lobe_name] if lobes[lobe_name] != float('inf') else profile_m
        off  = {'upper': -beam_half, 'central': 0.0, 'lower': beam_half}[lobe_name]
        x_pts = np.linspace(0, dist, 120)
        y_top = ant_agl - x_pts * math.tan((tilt - beam_half) * D2R)
        y_bot = ant_agl - x_pts * math.tan((tilt + beam_half) * D2R)

        fig_lobe.add_trace(go.Scatter(
            x=np.concatenate([x_pts, x_pts[::-1]]),
            y=np.concatenate([y_top, y_bot[::-1]]),
            fill='toself', fillcolor=hex_to_rgba(color, 0.22),
            line=dict(color=color, width=0.8),
            name=label, mode='lines', hoverinfo='skip'
        ))
        angle = (tilt + off) * D2R
        fig_lobe.add_trace(go.Scatter(
            x=[0, dist],
            y=[ant_agl, ant_agl - dist * math.tan(angle)],
            mode='lines',
            line=dict(color=color, width=2, dash='dot'),
            showlegend=False,
            hovertemplate=f'{label}: %{{x:.0f}}m<extra></extra>'
        ))

    # Intersections (AGL)
    for lobe_name, (int_d, int_e) in intersections.items():
        color = C[lobe_name]
        lbl_s = {'upper': 'Sup', 'central': 'Cen', 'lower': 'Inf'}[lobe_name]
        agl_at = int_e - site_elev
        fig_lobe.add_trace(go.Scatter(
            x=[int_d], y=[agl_at], mode='markers',
            marker=dict(size=9, color=color, symbol='x-open', line=dict(width=2)),
            showlegend=False,
            hovertemplate=f'Int.{lbl_s} Dist:{int_d:.0f}m AGL:{agl_at:.1f}m<extra></extra>'
        ))

    fig_lobe.add_trace(go.Scatter(
        x=[0], y=[ant_agl], mode='markers+text',
        marker=dict(size=12, color=C['antenna'], symbol='triangle-up'),
        text=['Antena'], textposition='top right',
        textfont=dict(size=8), name='Antena'
    ))
    fig_lobe.add_hline(y=0, line_color='rgba(150,150,150,0.35)', line_width=1)

    fig_lobe.update_layout(
        xaxis_title='Distancia (m)',
        yaxis_title='Altura AGL (m)',
        template='plotly_dark',
        paper_bgcolor='rgba(0,0,0,0)',
        plot_bgcolor='rgba(0,0,0,0.25)',
        legend=dict(orientation='v', x=1.01, y=1, font=dict(size=9)),
        margin=dict(l=45, r=5, t=8, b=35),
    )

    # ══════════════════════════════════════════════════════════
    # RESULTS PANEL
    # ══════════════════════════════════════════════════════════
    def row(label, value, color='#d0d0d0'):
        return html.Div([
            html.Span(label + ': ', style={'color': '#777', 'fontSize': '0.73rem'}),
            html.Span(value, style={'color': color, 'fontWeight': '600', 'fontSize': '0.75rem'}),
        ], className="mb-1")

    def fmt(d):
        return f"{d:.1f} m" if d != float('inf') else "infinito"

    results = html.Div([
        html.Div("Parametros del sitio", style={**SEC_HEAD, 'marginTop': 0}),
        row("Latitud",     f"{lat:.8f}",        '#7fb3d3'),
        row("Longitud",    f"{lon:.8f}",         '#7fb3d3'),
        row("Azimut",      f"{azimuth:.1f}°",    '#e0e0e0'),
        row("Elev. sitio", f"{site_elev:.1f} m", '#f39c12'),
        row("AGL antena",  f"{ant_agl:.1f} m",   '#e0e0e0'),
        row("MSL antena",  f"{ant_abs:.1f} m",   '#f39c12'),
        row("Tilt",        f"{tilt:.1f}°",       '#e0e0e0'),
        row("V. Beam",     f"{vbeam:.1f}°",      '#e0e0e0'),
        row("H. Beam",     f"{h_bw:.0f}°",       '#e0e0e0'),
        html.Hr(style={'borderColor': '#2a2a2a', 'margin': '5px 0'}),
        html.Div("Lobulos teoricos (plano)", style=SEC_HEAD),
        row("Superior",  fmt(d_upper),   C['upper']),
        row("Central",   fmt(d_central), C['central']),
        row("Inferior",  fmt(d_lower),   C['lower']),
        html.Hr(style={'borderColor': '#2a2a2a', 'margin': '5px 0'}),
        html.Div("Interseccion real con terreno", style=SEC_HEAD),
        row("Superior",  fmt(intersections['upper'][0]),   C['upper']),
        row("Central",   fmt(intersections['central'][0]), C['central']),
        row("Inferior",  fmt(intersections['lower'][0]),   C['lower']),
        html.Hr(style={'borderColor': '#2a2a2a', 'margin': '5px 0'}),
        html.Div("Relieve", style=SEC_HEAD),
        row("Dataset",       dataset),
        row("Muestras",      str(n_samples)),
        row("Long. perfil",  f"{profile_m:.0f} m"),
        row("Elev. inicial", f"{elevations[0]:.1f} m"),
        row("Elev. final",   f"{elevations[-1]:.1f} m"),
        row("Elev. minima",  f"{min(elevations):.1f} m"),
        row("Elev. maxima",  f"{max(elevations):.1f} m"),
    ])

    elev_display = html.Small(
        [html.I(className="fas fa-mountain me-1", style={'color': '#f39c12'}),
         f"Elev. sitio: {site_elev:.1f} m MSL  ({dataset})"],
        style={'color': '#f39c12', 'fontSize': '0.73rem'}
    )

    store = {
        'lat': lat, 'lon': lon, 'azimuth': azimuth,
        'tilt': tilt, 'ant_agl': ant_agl, 'vbeam': vbeam,
        'h_bw': h_bw, 'site_elev': site_elev, 'dataset': dataset,
        'lobes': {k: (v if v != float('inf') else -1) for k, v in lobes.items()},
        # Extra fields for comprehensive PDF
        'profile_m':    profile_m,
        'n_samples':    n_samples,
        'profile_mode': profile_mode,
        'calc_mode':    calc_mode,
    }

    status = dbc.Alert(
        [html.I(className="fas fa-check-circle me-2"),
         f"Analisis completado. Elev. sitio: {site_elev:.1f} m MSL"],
        color="success", dismissable=True, duration=6000,
        style={'fontSize': '0.75rem', 'padding': '6px 10px'}
    )

    # Serialize intersections for PDF/ruler callbacks
    intersections_serial = {k: list(v) for k, v in intersections.items()}

    return (fig_map, fig_terrain, fig_lobe,
            results, elev_display, store, status, None,
            intersections_serial, list(elevations))


# ─────────────────────────────────────────────────────────────
# KML DOWNLOAD
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('download-kml', 'data'),
    Input('download-kml-btn', 'n_clicks'),
    State('analysis-store', 'data'),
    prevent_initial_call=True
)
def download_kml(n_clicks, store):
    if not store:
        return None
    lobes_dist = {k: (v if v >= 0 else float('inf')) for k, v in store['lobes'].items()}
    kml = generate_kml(
        store['lat'], store['lon'], store['azimuth'],
        lobes_dist, store['ant_agl'], store['tilt'],
        store['vbeam'], store['site_elev'], store.get('h_bw', 65)
    )
    fname = (f"sector_{store['lat']:.6f}_{store['lon']:.6f}"
             f"_az{store['azimuth']:.0f}_tilt{store['tilt']:.1f}.kml")
    return dict(content=kml, filename=fname)


# ─────────────────────────────────────────────────────────────
# RULER CALLBACK — map click → measure distance + azimuth
# ─────────────────────────────────────────────────────────────

@app.callback(
    Output('ruler-store',      'data'),
    Output('ruler-result',     'children'),
    Output('ruler-map-store',  'data'),
    Input('coverage-map',      'clickData'),
    State('ruler-store',       'data'),
    State('coverage-map',      'figure'),
    State('ruler-btn',         'n_clicks'),
    prevent_initial_call=True
)
def ruler_click(click_data, ruler_store, current_fig, ruler_active):
    # Only active when ruler button has been clicked an odd number of times
    if not ruler_active or ruler_active % 2 == 0:
        return ruler_store, html.Span("Regla inactiva. Presiona 'Activar Regla'.",
                                       style={'color': '#555'}), None
    if not click_data:
        return ruler_store, html.Span("Haz clic en el mapa...", style={'color': '#888'}), None

    pt = click_data['points'][0]
    click_lat = pt.get('lat')
    click_lon = pt.get('lon')
    if click_lat is None or click_lon is None:
        return ruler_store, html.Span("Clic fuera del mapa.", style={'color': '#888'}), None

    store = ruler_store or {}

    if 'pt1' not in store:
        # First click — store origin
        store['pt1'] = {'lat': click_lat, 'lon': click_lon}
        result = html.Div([
            html.I(className="fas fa-map-pin me-1", style={'color': '#f39c12'}),
            html.Span(f"Origen: {click_lat:.6f}, {click_lon:.6f}",
                      style={'color': '#f39c12'}),
            html.Br(),
            html.Span("Haz clic en el destino...", style={'color': '#888', 'fontSize': '0.7rem'}),
        ])
        return store, result, None

    else:
        # Second click — compute and draw
        p1 = store['pt1']
        lat1, lon1 = p1['lat'], p1['lon']
        lat2, lon2 = click_lat, click_lon

        # Haversine distance
        R = EARTH_RADIUS
        phi1, phi2 = math.radians(lat1), math.radians(lat2)
        dphi   = math.radians(lat2 - lat1)
        dlambda= math.radians(lon2 - lon1)
        a = math.sin(dphi/2)**2 + math.cos(phi1)*math.cos(phi2)*math.sin(dlambda/2)**2
        dist_m = 2 * R * math.asin(math.sqrt(a))

        # Azimuth (bearing)
        y = math.sin(dlambda) * math.cos(phi2)
        x = math.cos(phi1)*math.sin(phi2) - math.sin(phi1)*math.cos(phi2)*math.cos(dlambda)
        az = (math.degrees(math.atan2(y, x)) + 360) % 360

        dist_km = dist_m / 1000

        # Draw line on map
        fig = go.Figure(current_fig)
        # Remove old ruler traces
        fig.data = tuple(t for t in fig.data if getattr(t, 'name', '') != '📏 Regla')

        fig.add_trace(go.Scattermapbox(
            lat=[lat1, lat2], lon=[lon1, lon2],
            mode='lines+markers+text',
            line=dict(color='#f1c40f', width=3),
            marker=dict(size=[10, 10], color=['#f1c40f', '#e74c3c']),
            text=['', f'{dist_km:.2f}km / {az:.1f}°'],
            textposition='top right',
            textfont=dict(size=11, color='#f1c40f'),
            name='📏 Regla',
        ))
        result = html.Div([
            html.Div([
                html.I(className="fas fa-ruler-combined me-1", style={'color': '#f1c40f'}),
                html.Span("Medicion:", style={'color': '#aaa', 'fontSize': '0.7rem'}),
            ]),
            html.Div([
                html.Span("Distancia: ", style={'color': '#888'}),
                html.Span(f"{dist_m:.1f} m  ({dist_km:.3f} km)",
                          style={'color': '#f1c40f', 'fontWeight': '700'}),
            ]),
            html.Div([
                html.Span("Azimut: ", style={'color': '#888'}),
                html.Span(f"{az:.2f}°", style={'color': '#e74c3c', 'fontWeight': '700'}),
            ]),
            html.Div([
                html.Span(f"De: {lat1:.6f},{lon1:.6f}",
                          style={'color': '#666', 'fontSize': '0.68rem'}),
            ]),
            html.Div([
                html.Span(f"A: {lat2:.6f},{lon2:.6f}",
                          style={'color': '#666', 'fontSize': '0.68rem'}),
            ]),
        ])

        # Reset for next measurement
        new_store = {}
        return new_store, result, fig.to_dict()



@app.callback(
    Output('coverage-map', 'figure'),
    Input('map-figure-store',  'data'),
    Input('ruler-map-store',   'data'),
    prevent_initial_call=True
)
def render_coverage_map(base_fig, ruler_fig):
    from dash import callback_context
    from dash.exceptions import PreventUpdate
    triggered = callback_context.triggered[0]['prop_id'] if callback_context.triggered else ''
    if 'ruler-map-store' in triggered and ruler_fig is not None:
        return ruler_fig
    if 'map-figure-store' in triggered and base_fig is not None:
        return base_fig
    raise PreventUpdate


@app.callback(
    Output('ruler-btn', 'color'),
    Output('ruler-btn', 'children'),
    Input('ruler-btn', 'n_clicks'),
    prevent_initial_call=True
)
def toggle_ruler_btn(n):
    if n and n % 2 == 1:
        return 'warning', [html.I(className="fas fa-ruler me-2"), "Regla ACTIVA (clic mapa)"]
    return 'secondary', [html.I(className="fas fa-ruler me-2"), "Activar Regla"]


# ─────────────────────────────────────────────────────────────
# PDF EXPORT CALLBACK
# ─────────────────────────────────────────────────────────────

# PDF export handled by /generate-pdf Flask route (no Dash callback needed)


# ─────────────────────────────────────────────────────────────
# RUN
# ─────────────────────────────────────────────────────────────

server = app.server  # Expose Flask server for gunicorn

if __name__ == '__main__':
    import os
    port = int(os.environ.get('PORT', 8050))
    app.run(debug=False, host='0.0.0.0', port=port)