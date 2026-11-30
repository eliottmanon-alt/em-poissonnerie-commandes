# -*- coding: utf-8 -*-
"""Connexion et synchronisation avec l'espace membre de la Criée de La Rochelle.

Le mot de passe n'est jamais écrit dans les fichiers de données de l'application :
quand l'utilisateur demande de le mémoriser, il est confié au gestionnaire de mots
de passe du système via ``keyring`` (Gestionnaire d'identifiants Windows sous Windows).
"""
from __future__ import annotations

import csv
import html
import io
import http.cookiejar
import json
import re
import unicodedata
import zipfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
import os

BASE_URL = "https://www.larochellepeche.eu/php/"
LOGIN_URL = urllib.parse.urljoin(BASE_URL, "site.php")
SERVICE_NAME = "EM_Poissonnerie_Criee_La_Rochelle"

if os.name == 'nt':
    DATA_DIR = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'EM_Poissonnerie' / 'data'
else:
    DATA_DIR = Path.home() / '.em_poissonnerie' / 'data'
DATA_DIR.mkdir(parents=True, exist_ok=True)
SETTINGS_PATH = DATA_DIR / 'criee_rochelle.json'


class CrieeError(RuntimeError):
    pass


def _load_keyring():
    try:
        import keyring
        return keyring
    except Exception:
        return None


def _read_settings():
    try:
        if SETTINGS_PATH.exists():
            data = json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _write_settings(data):
    SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def saved_username():
    return str(_read_settings().get('username', '') or '').strip()


def load_credentials():
    data = _read_settings()
    username = str(data.get('username', '') or '').strip()
    password = ''
    if username and data.get('remember_password'):
        kr = _load_keyring()
        if kr is not None:
            try:
                password = kr.get_password(SERVICE_NAME, username) or ''
            except Exception:
                password = ''
    return username, password


def save_credentials(username, password, remember_password=True):
    username = str(username or '').strip()
    if not username:
        raise ValueError("L'identifiant Criée est obligatoire.")
    old = _read_settings()
    old_username = str(old.get('username', '') or '').strip()
    kr = _load_keyring()

    if kr is not None and old_username and old_username != username:
        try:
            kr.delete_password(SERVICE_NAME, old_username)
        except Exception:
            pass

    if remember_password:
        if kr is None:
            raise CrieeError("Le gestionnaire sécurisé de mots de passe n'est pas disponible. Relancez l'installateur V4.0.")
        if password:
            try:
                kr.set_password(SERVICE_NAME, username, password)
            except Exception as exc:
                raise CrieeError(f"Impossible d'enregistrer le mot de passe dans Windows : {exc}") from exc
        elif not (old_username == username and old.get('remember_password')):
            raise ValueError("Saisissez le mot de passe avant de demander sa mémorisation.")
    else:
        if kr is not None:
            try:
                kr.delete_password(SERVICE_NAME, username)
            except Exception:
                pass

    _write_settings({'username': username, 'remember_password': bool(remember_password)})


def clear_saved_password(username=None):
    data = _read_settings()
    username = str(username or data.get('username', '') or '').strip()
    kr = _load_keyring()
    if kr is not None and username:
        try:
            kr.delete_password(SERVICE_NAME, username)
        except Exception:
            pass
    data['remember_password'] = False
    _write_settings(data)


def _strip_accents(text):
    value = unicodedata.normalize('NFD', str(text or ''))
    return ''.join(ch for ch in value if unicodedata.category(ch) != 'Mn').casefold().strip()


def _decode_response(response, payload):
    charset = None
    try:
        charset = response.headers.get_content_charset()
    except Exception:
        pass
    for enc in [charset, 'utf-8', 'cp1252', 'latin-1']:
        if not enc:
            continue
        try:
            return payload.decode(enc)
        except Exception:
            continue
    return payload.decode('latin-1', errors='replace')


class _FormInputParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = {}
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get('name')
        if name:
            self.values[str(name).upper()] = attrs.get('value', '')


class _FormsParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []
        self.current = None
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        tag = tag.lower()
        if tag == 'form':
            self.current = {
                'action': attrs.get('action', ''),
                'method': str(attrs.get('method', 'get')).lower(),
                'inputs': [],
            }
        elif tag == 'input' and self.current is not None:
            self.current['inputs'].append({
                'name': attrs.get('name', ''), 'value': attrs.get('value', ''),
                'type': str(attrs.get('type', 'text')).lower(), 'checked': 'checked' in attrs
            })
    def handle_endtag(self, tag):
        if tag.lower() == 'form' and self.current is not None:
            self.forms.append(self.current)
            self.current = None


def _purchase_form_details(text):
    """Retourne l'action et les valeurs réellement envoyées par le formulaire Mes achats.

    Le portail de La Rochelle contient des champs cachés indispensables (par ex.
    CR_CODE et DATE) ainsi qu'un bouton submit nommé ``submitted``. Un navigateur
    les envoie automatiquement ; le connecteur doit faire pareil.
    """
    parser = _FormsParser(); parser.feed(text)
    for form in parser.forms:
        inputs = form.get('inputs', [])
        names = {str(x.get('name', '')).upper() for x in inputs}
        if {'DEBUT', 'FIN'}.issubset(names):
            values = {}
            for item in inputs:
                name = str(item.get('name', '') or '').strip()
                if not name:
                    continue
                typ = str(item.get('type', 'text') or 'text').lower()
                # Les boutons non soumis et les radios non cochées ne font pas partie
                # du POST d'un navigateur. Le bouton submit cliqué, lui, en fait partie.
                if typ in ('radio', 'checkbox') and not item.get('checked'):
                    continue
                if typ in ('button', 'reset', 'file', 'image'):
                    continue
                values[name] = item.get('value', '')
            return form.get('action', ''), values
    return '', {}


def _purchase_form_action(text):
    # Compatibilité avec les appels/diagnostics existants.
    return _purchase_form_details(text)[0]


def _sanitize_diagnostic(text):
    text = str(text or '')
    text = re.sub(r'(PHPSESSID=)[A-Za-z0-9,\-]+', r'\1[MASQUE]', text, flags=re.I)
    text = re.sub(r'(<input[^>]+name=["\'](?:LOGIN|PASSWORD)["\'][^>]+value=["\'])[^"\']*', r'\1[MASQUE]', text, flags=re.I)
    return text


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self._row = None
        self._loose_row = []
        self._cell = None
        self._parts = []
        self._cell_is_loose = False
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == 'tr':
            # Le vieux portail de la Criée produit un HTML non conforme : les <th>
            # de l'en-tête sont directement dans <table>, sans <tr>. On garde ces
            # cellules puis on les transforme en ligne d'en-tête au début du premier
            # vrai <tr>. Chrome tolère ce HTML ; notre parseur doit faire pareil.
            if self._loose_row:
                if any(str(x).strip() for x in self._loose_row):
                    self.rows.append(self._loose_row)
                self._loose_row = []
            self._row = []
        elif tag in ('td', 'th'):
            if self._row is not None or tag == 'th':
                self._cell = tag
                self._parts = []
                self._cell_is_loose = self._row is None
        elif tag == 'br' and self._cell:
            self._parts.append(' ')
    def handle_data(self, data):
        if self._cell:
            self._parts.append(data)
    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ('td', 'th') and self._cell:
            text = re.sub(r'\s+', ' ', ''.join(self._parts)).strip()
            if self._cell_is_loose:
                self._loose_row.append(text)
            elif self._row is not None:
                self._row.append(text)
            self._cell = None
            self._parts = []
            self._cell_is_loose = False
        elif tag == 'tr' and self._row is not None:
            if any(str(x).strip() for x in self._row):
                self.rows.append(self._row)
            self._row = None


def _query_with_session(path, session_id):
    url = urllib.parse.urljoin(BASE_URL, path)
    if session_id:
        sep = '&' if '?' in url else '?'
        url += sep + urllib.parse.urlencode({'PHPSESSID': session_id})
    return url


def _extract_session_id(url, text):
    for source in (url, text):
        m = re.search(r'PHPSESSID=([A-Za-z0-9,-]+)', source or '')
        if m:
            return m.group(1)
    return ''


def _extract_href(text, needle):
    # Le site est en ancien HTML et peut utiliser &amp; ou & brut.
    pattern = rf'href=["\']([^"\']*{re.escape(needle)}[^"\']*)["\']'
    m = re.search(pattern, text, re.I)
    return html.unescape(m.group(1)) if m else ''


def _extract_anchor_by_text(text, wanted_text):
    """Trouve un lien du vieux portail à partir de son libellé visible."""
    wanted = _strip_accents(wanted_text)
    for m in re.finditer(r'<a\b[^>]*\bhref\s*=\s*(["\'])(.*?)\1[^>]*>(.*?)</a>', text or '', re.I | re.S):
        label = re.sub(r'<[^>]+>', ' ', html.unescape(m.group(3)))
        label = _strip_accents(re.sub(r'\s+', ' ', label).strip())
        if wanted in label:
            return html.unescape(m.group(2))
    return ''


def _html_sale_catalog_rows(text):
    """Extrait le catalogue de vente courant, lot par lot, sans supposer un HTML valide."""
    parser = _TableParser(); parser.feed(text)
    aliases = {
        'vente':'vente','description':'description','date':'date','lot':'lot',
        "nom de l'espece":'espece','espece':'espece','t':'t','q':'q','p':'p',
        'poids':'poids','bateau':'bateau','cdt':'cdt','t. cdt':'type_cdt','t cdt':'type_cdt',
        'nb indiv':'nb_indiv','grp espece':'groupe_espece','groupe espece':'groupe_espece'
    }
    hi=None; mapping={}
    for i,row in enumerate(parser.rows):
        norm=[_strip_accents(x).replace('’',"'") for x in row]
        if 'lot' in norm and ('poids' in norm) and any('espece' in x for x in norm):
            hi=i
            for j,h in enumerate(norm):
                if h in aliases: mapping[j]=aliases[h]
                elif h.startswith('nom de l') and 'espece' in h: mapping[j]='espece'
            break
    if hi is None: return []
    out=[]
    for row in parser.rows[hi+1:]:
        d={}
        for j,key in mapping.items():
            if j<len(row): d[key]=str(row[j]).strip()
        if not d.get('lot') or not d.get('espece'): continue
        try: d['poids_num']=float(str(d.get('poids','0')).replace(' ','').replace(',','.'))
        except Exception: d['poids_num']=0.0
        out.append(d)
    return out

def _normalize_date(value):
    value = str(value or '').strip()
    for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(value, fmt).strftime('%d/%m/%Y')
        except ValueError:
            pass
    raise ValueError('Date invalide. Utilisez JJ/MM/AAAA.')


def _html_purchase_rows(text):
    """Extrait les lignes du tableau HTML de la Criée.

    On conserve volontairement aussi les valeurs chiffrées : sur certaines
    sessions de l'ancien portail, le tableau est bien généré alors que le lien
    CSV n'est pas présent. Cela nous donne un mode de secours sans perdre la
    traçabilité.
    """
    parser = _TableParser()
    parser.feed(text)
    wanted = {
        'vente': 'vente', 'lot': 'lot', 'code nat.': 'code_nat', 'code nat': 'code_nat',
        "nom de l'espece": 'espece', 'nom latin': 'latin', 't': 't', 'q': 'q', 'p': 'p',
        'prix': 'prix', 'quantite': 'quantite', 'valeur': 'valeur', 'cdt': 'conditionnement',
        'bateau': 'bateau', 'aire de peche': 'aire', 'zone de peche': 'zone',
        'engin de peche': 'engin'
    }
    header_index = None
    mapping = {}
    for i, row in enumerate(parser.rows):
        norm = [_strip_accents(x).replace('’', "'") for x in row]
        if 'vente' in norm and 'lot' in norm and 'nom latin' in norm:
            header_index = i
            for idx, name in enumerate(norm):
                if name in wanted:
                    mapping[wanted[name]] = idx
            break
    if header_index is None:
        return {}
    out = {}
    for row in parser.rows[header_index + 1:]:
        def cell(key):
            idx = mapping.get(key)
            return row[idx].strip() if idx is not None and idx < len(row) else ''
        sale, lot = cell('vente'), cell('lot')
        if not sale.isdigit() or not lot.isdigit():
            continue
        key = (sale, lot)
        out[key] = {
            'vente': sale, 'lot': lot, 'code_nat': cell('code_nat'), 'espece': cell('espece'),
            'latin': cell('latin'), 't': cell('t'), 'q': cell('q'), 'p': cell('p'),
            'prix': cell('prix'), 'quantite': cell('quantite'), 'valeur': cell('valeur'),
            'conditionnement': cell('conditionnement'), 'bateau': cell('bateau'),
            'aire': cell('aire'), 'zone': cell('zone'), 'engin': cell('engin')
        }
    return out




def _html_market_average_rows(text, market_date):
    """Parse « Prix moyens par criée » sans mélanger les références métier.

    Le portail est ancien et ses intitulés changent suivant les années. On classe
    donc les colonnes par leur sens (espèce, taille, qualité, présentation...) au
    lieu d'exiger une orthographe exacte de l'en-tête.
    """
    parser = _TableParser(); parser.feed(text)

    def norm(value):
        value = _strip_accents(value).replace('’', "'")
        return re.sub(r'[^a-z0-9]+', ' ', value).strip()

    def classify(h):
        h = norm(h)
        if not h: return None
        if h in ('t', 'taille') or h.startswith('taille ') or 'calibre' in h or h == 'categorie': return 'taille'
        if h in ('q', 'qualite') or h.startswith('qualite '): return 'qualite'
        if h in ('p', 'presentation') or h.startswith('presentation '): return 'presentation'
        if 'code' in h and ('espece' in h or h in ('code','code esp')): return 'code_espece'
        if 'latin' in h or 'scientifique' in h: return 'latin'
        if ('nom' in h and 'espece' in h) or h in ('espece','designation','libelle','produit','nom produit'): return 'espece'
        if h.startswith('poids') or h.startswith('quantite') or h in ('kg','qte'): return 'poids'
        if h.startswith('valeur') or h.startswith('montant'): return 'valeur'
        if h.startswith('prix') and ('moy' in h or h == 'prix' or 'kg' in h): return 'prix_moyen'
        return None

    # Cherche le meilleur en-tête. Le bon tableau doit au minimum contenir une
    # espèce + un poids/une quantité + un prix. Cela évite de prendre un tableau
    # de navigation du vieux site pour le tableau de marché.
    header_index = None; mapping = {}; best_score = -1
    for i, row in enumerate(parser.rows):
        candidate = {}
        for idx, raw in enumerate(row):
            key = classify(raw)
            if key is not None and key not in candidate:
                candidate[key] = idx
        required = sum(k in candidate for k in ('espece','poids','prix_moyen'))
        detail = sum(k in candidate for k in ('taille','qualite','presentation'))
        score = required * 10 + detail
        if required >= 2 and ('poids' in candidate or 'prix_moyen' in candidate) and score > best_score:
            header_index, mapping, best_score = i, candidate, score

    if header_index is None:
        return []

    out = []
    last_species = ''; last_code = ''; last_latin = ''
    for row in parser.rows[header_index + 1:]:
        def cell(k):
            idx = mapping.get(k)
            return row[idx].strip() if idx is not None and idx < len(row) else ''

        # Certains tableaux utilisent des cellules visuellement fusionnées : le nom
        # de l'espèce n'est écrit que sur la première ligne, puis les tailles suivent.
        raw_species = cell('espece'); raw_code = cell('code_espece'); raw_latin = cell('latin')
        marker = norm(raw_species)
        if marker.startswith('total') or marker.startswith('sous total'):
            continue
        if raw_species:
            last_species = raw_species
            if raw_code: last_code = raw_code
            if raw_latin: last_latin = raw_latin
        espece = raw_species or last_species
        code = raw_code or last_code
        latin = raw_latin or last_latin
        if not espece:
            continue

        poids = _parse_decimal(cell('poids'))
        valeur = _parse_decimal(cell('valeur'))
        prix = _parse_decimal(cell('prix_moyen'))
        # Ignore les lignes décoratives/sous-totaux, mais garde une vraie référence
        # même si une des valeurs quantitatives vaut zéro.
        if not any((poids, valeur, prix)):
            continue
        out.append({
            'date': market_date, 'code_espece': code, 'espece': espece, 'latin': latin,
            'taille': cell('taille'), 'qualite': cell('qualite'), 'presentation': cell('presentation'),
            'poids': poids, 'valeur': valeur, 'prix_moyen': prix, 'source': 'CRIÉE LA ROCHELLE'
        })
    return out

def _parse_decimal(value):
    try:
        return float(str(value or '').replace(' ', '').replace(',', '.'))
    except Exception:
        return 0.0


def _html_rows_to_rows(html_rows, period_start):
    result = []
    for (sale, lot), d in html_rows.items():
        price = _parse_decimal(d.get('prix'))
        qty = _parse_decimal(d.get('quantite'))
        value = _parse_decimal(d.get('valeur'))
        species = str(d.get('espece') or '').strip()
        boat = str(d.get('bateau') or '').strip()
        code = str(d.get('code_nat') or '').strip()
        taille = ' '.join(x for x in (d.get('t'), d.get('q'), d.get('p')) if str(x or '').strip()).strip()
        achat_id = f"LR|{period_start}|{sale}|{lot}|{code}|{boat}"
        result.append({
            'source': 'CRIÉE LA ROCHELLE', 'espece': species, 'latin': str(d.get('latin') or '').strip(),
            'taille': taille, 'taille_criee': str(d.get('t') or '').strip(), 'qualite': str(d.get('q') or '').strip(), 'presentation': str(d.get('p') or '').strip(), 'prix_achat': price, 'quantite': qty, 'zone': str(d.get('zone') or '').strip(),
            'engin': str(d.get('engin') or '').strip(), 'achat_id': achat_id, 'date_achat': period_start,
            'vente': sale, 'lot': lot, 'code_nat': code, 'bateau': boat,
            'aire': str(d.get('aire') or '').strip(), 'valeur_achat': value,
            'conditionnement': str(d.get('conditionnement') or '').strip(),
            'engin_code': str(d.get('engin') or '').split(' - ', 1)[0].strip(),
            'zone_code': str(d.get('zone') or '').split(' - ', 1)[0].strip(),
            'bateau_id': '', 'date_peche': '', 'sanitaire': '',
        })
    return result

def _csv_to_rows(payload, html_rows):
    text = None
    for enc in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = payload.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    if text is None:
        text = payload.decode('latin-1', errors='replace')

    result = []
    reader = csv.reader(text.splitlines(), delimiter=';', quotechar='"')
    for cols in reader:
        if len(cols) < 27:
            continue
        def g(i):
            return str(cols[i]).strip() if i < len(cols) else ''
        sale, lot = g(1), g(2)
        if not sale.isdigit() or not lot.isdigit():
            continue
        details = html_rows.get((sale, lot), {})
        try:
            qty = float(g(16).replace(',', '.')) / 1000.0
            price = float(g(17).replace(',', '.')) / 100.0
            value = float(g(18).replace(',', '.')) / 100.0
        except ValueError:
            continue
        presentation = ''.join(x for x in (g(11), g(12), g(13)) if x)
        taille = ' '.join(x for x in (g(9), g(10), presentation) if x).strip()
        aire = details.get('aire') or ' - '.join(x for x in (g(21), g(22)) if x)
        zone = details.get('zone') or ' - '.join(x for x in (g(23), g(24)) if x)
        engin = details.get('engin') or ' - '.join(x for x in (g(25), g(26)) if x)
        species = details.get('espece') or g(8)
        latin = details.get('latin', '')
        boat = details.get('bateau') or g(5)
        achat_id = g(3) or f"{g(0)}|{sale}|{lot}|{g(7)}|{boat}"
        result.append({
            'source': 'CRIÉE LA ROCHELLE',
            'espece': species,
            'latin': latin,
            'taille': taille,
            'taille_criee': g(9),
            'qualite': g(10),
            'presentation': presentation,
            'prix_achat': price,
            'quantite': qty,
            'zone': zone,
            'engin': engin,
            'achat_id': achat_id,
            'date_achat': g(0),
            'vente': sale,
            'lot': lot,
            'code_nat': details.get('code_nat') or g(7),
            'bateau': boat,
            'aire': aire,
            'valeur_achat': value,
            'conditionnement': g(20),
            'engin_code': g(25),
            'zone_code': g(23),
            'bateau_id': g(4),
            'date_peche': g(15),
            'sanitaire': g(27),
        })
    return result


def _latin_from_print_pdf(pdf_payload, rows):
    """Complète les noms latins à partir du PDF d'impression du portail.

    Le CSV de la Criée ne contient pas le nom latin. Le tableau HTML l'affiche,
    mais l'ancien portail renvoie parfois un HTML allégé au client HTTP alors que
    le PDF d'impression contient bien toutes les colonnes. Cette fonction utilise
    ce PDF comme source de secours, sans OCR : le texte du PDF est natif.
    """
    try:
        import pdfplumber
    except Exception:
        return {}
    try:
        with pdfplumber.open(io.BytesIO(pdf_payload)) as pdf:
            lines = []
            for page in pdf.pages:
                text = page.extract_text(x_tolerance=2, y_tolerance=3) or ''
                lines.extend(re.sub(r'\s+', ' ', line).strip() for line in text.splitlines() if line.strip())
    except Exception:
        return {}

    found = {}
    for row in rows:
        if str(row.get('latin') or '').strip():
            continue
        species = str(row.get('espece') or '').strip()
        code = str(row.get('code_nat') or '').strip()
        sale = str(row.get('vente') or '').strip()
        lot = str(row.get('lot') or '').strip()
        if not species:
            continue
        sp_norm = _strip_accents(species)
        for line in lines:
            line_norm = _strip_accents(line)
            if sp_norm not in line_norm:
                continue
            score = 1
            if code and code in line:
                score += 4
            if sale and re.search(rf'(^|\s){re.escape(sale)}(\s|$)', line):
                score += 1
            if lot and re.search(rf'(^|\s){re.escape(lot)}(\s|$)', line):
                score += 1
            m = re.search(re.escape(species) + r'\s+(.+)', line, flags=re.I)
            if not m:
                continue
            tokens = m.group(1).strip().split()
            latin_tokens = []
            for tok in tokens:
                if any(ch.isdigit() for ch in tok):
                    break
                clean = tok.strip(' ,;:')
                if clean:
                    latin_tokens.append(clean)
                if len(latin_tokens) >= 4:
                    break
            candidate = ' '.join(latin_tokens).strip()
            parts = candidate.split()
            if len(parts) < 2:
                continue
            if not parts[0][:1].isalpha() or not parts[1][:1].isalpha():
                continue
            key = (sale, lot, code, species)
            old = found.get(key)
            if old is None or score > old[0]:
                found[key] = (score, candidate)
    return {key: value for key, (_score, value) in found.items()}


def _apply_latin_fallback(rows, latin_map):
    if not latin_map:
        return rows
    by_code_species = {}
    by_species = {}
    for (sale, lot, code, species), latin in latin_map.items():
        if code:
            by_code_species[(code, _strip_accents(species))] = latin
        by_species.setdefault(_strip_accents(species), latin)
    for row in rows:
        if str(row.get('latin') or '').strip():
            continue
        key = (str(row.get('vente') or '').strip(), str(row.get('lot') or '').strip(),
               str(row.get('code_nat') or '').strip(), str(row.get('espece') or '').strip())
        latin = latin_map.get(key)
        if not latin:
            latin = by_code_species.get((key[2], _strip_accents(key[3])))
        if not latin:
            latin = by_species.get(_strip_accents(key[3]))
        if latin:
            row['latin'] = latin
    return rows


@dataclass
class SyncResult:
    rows: list
    csv_filename: str = ''
    period_start: str = ''
    period_end: str = ''


class CrieeLaRochelleClient:
    def __init__(self, timeout=20):
        self.timeout = timeout
        self.cookiejar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookiejar))
        self.opener.addheaders = [
            ('User-Agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0.0.0 Safari/537.36'),
            ('Accept', 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8'),
            ('Accept-Language', 'fr-FR,fr;q=0.9'),
        ]
        self.session_id = ''
        self.purchases_href = ''
        self.last_diagnostic_path = ''

    def _request(self, url, data=None, referer=None):
        headers = {
            'Cache-Control': 'no-cache',
            'Pragma': 'no-cache',
        }
        if referer:
            headers['Referer'] = referer
        if data is not None:
            headers['Origin'] = 'https://www.larochellepeche.eu'
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        # Certains vieux réglages PHP de ce portail propagent la session par URL,
        # d'autres par cookie. Si nous avons récupéré le SID dans les liens HTML mais
        # pas dans CookieJar, on envoie aussi explicitement le cookie PHPSESSID.
        if self.session_id:
            # Force la même valeur en URL et en cookie. Sur ce portail, PHPSESSID
            # est parfois réécrit dans les liens ; une ancienne valeur de cookie
            # peut sinon prendre le dessus et ouvrir une session différente.
            headers['Cookie'] = f'PHPSESSID={self.session_id}'
        body = urllib.parse.urlencode(data).encode('ascii') if data is not None else None
        request = urllib.request.Request(url, data=body, headers=headers)
        try:
            response = self.opener.open(request, timeout=self.timeout)
            payload = response.read()
            # Le portail peut transmettre/renouveler PHPSESSID par URL ou cookie.
            # On garde toujours la valeur la plus récente afin de reproduire le
            # comportement du navigateur, qui la remet dans les liens du menu.
            text = _decode_response(response, payload)
            sid = _extract_session_id(response.geturl(), text)
            if not sid:
                for cookie in self.cookiejar:
                    if str(cookie.name).upper() == 'PHPSESSID' and cookie.value:
                        sid = str(cookie.value)
                        break
            if sid:
                self.session_id = sid
            return response, payload
        except Exception as exc:
            raise CrieeError(f"Connexion au site de la Criée impossible : {exc}") from exc

    def _write_diagnostic(self, stage, response=None, payload=b'', notes=None):
        """Crée sur le Bureau un diagnostic expurgé des données de session.

        Aucun mot de passe ni identifiant de session n'est conservé. Le fichier ne
        sert qu'à comprendre la réponse HTML exacte de l'ancien portail.
        """
        try:
            text = ''
            if response is not None and payload is not None:
                text = _decode_response(response, payload)
            safe_html = _sanitize_diagnostic(text)
            meta = {
                'stage': stage,
                'date': datetime.now().isoformat(timespec='seconds'),
                'final_url': _sanitize_diagnostic(response.geturl()) if response is not None else '',
                'status': getattr(response, 'status', ''),
                'response_bytes': len(payload or b''),
                'session_cookie_present': any(str(c.name).upper() == 'PHPSESSID' and bool(c.value) for c in self.cookiejar),
                'session_id_known': bool(self.session_id),
                'purchases_href_found': bool(self.purchases_href),
                'notes': notes or {},
            }
            target_dir = DATA_DIR
            desktop = Path.home() / 'Desktop'
            if desktop.exists() and desktop.is_dir():
                target_dir = desktop
            target = target_dir / 'DIAGNOSTIC_CRIEE_LA_ROCHELLE.zip'
            with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as zf:
                zf.writestr('diagnostic.txt', json.dumps(meta, ensure_ascii=False, indent=2))
                zf.writestr('reponse_criee.html', safe_html)
            self.last_diagnostic_path = str(target)
            return str(target)
        except Exception:
            self.last_diagnostic_path = ''
            return ''

    def login(self, username, password):
        username = str(username or '').strip()
        if not username or not password:
            raise CrieeError("Identifiant ou mot de passe Criée manquant.")

        # On lit d'abord la page pour récupérer la valeur exacte du bouton VALIDer.
        response, payload = self._request(LOGIN_URL)
        login_page = _decode_response(response, payload)
        form = _FormInputParser(); form.feed(login_page)
        submit_value = form.values.get('VALIDER', 'Valider')
        response, payload = self._request(
            LOGIN_URL,
            {'LOGIN': username, 'PASSWORD': password, 'VALIDER': submit_value},
            referer=LOGIN_URL,
        )
        text = _decode_response(response, payload)
        self.session_id = _extract_session_id(response.geturl(), text)
        # Suivant la configuration PHP du serveur, l'identifiant de session peut
        # n'apparaître que dans le cookie PHPSESSID et pas dans l'URL renvoyée.
        if not self.session_id:
            for cookie in self.cookiejar:
                if str(cookie.name).upper() == 'PHPSESSID' and cookie.value:
                    self.session_id = str(cookie.value)
                    break
        normalized = _strip_accents(text)
        if 'deconnexion' not in normalized or 'bienvenue' not in normalized:
            raise CrieeError("La Criée a refusé la connexion. Vérifiez l'identifiant et le mot de passe.")
        self.purchases_href = _extract_href(text, 'achats_ventes.php')

        # Dans Chrome, après le POST de connexion, le site charge automatiquement
        # la page d'accueil dans l'iframe « principale ». Cet appel fait partie du
        # parcours réel du vieux portail et peut initialiser des variables de session.
        site_session_url = _query_with_session('site.php', self.session_id)
        accueil_url = _query_with_session('accueil.php', self.session_id)
        sep = '&' if '?' in accueil_url else '?'
        accueil_url += sep + urllib.parse.urlencode({'init': '1'})
        try:
            site_response, site_payload = self._request(site_session_url, referer=LOGIN_URL)
            site_text = _decode_response(site_response, site_payload)
            self.purchases_href = _extract_href(site_text, 'achats_ventes.php') or self.purchases_href
            self._request(accueil_url, referer=site_session_url)
        except CrieeError:
            # La connexion est déjà validée. Une erreur sur l'accueil ne doit pas
            # masquer le vrai diagnostic de la page « Mes achats ».
            pass
        return True


    def _market_species_links(self, overview_html, base_url):
        """Retourne les liens détail espèce de la page Prix moyens."""
        links=[]; seen=set()
        anchor_re = re.compile(r"<a\b[^>]*\bhref\s*=\s*([\"'])(.*?)\1[^>]*>(.*?)</a>", re.I | re.S)
        for m in anchor_re.finditer(overview_html):
            href=html.unescape(m.group(2)).strip()
            if 'prix_moyens.php' not in href.lower() or 'es_desc=' not in href.lower():
                continue
            label=re.sub(r'<[^>]+>', ' ', m.group(3))
            label=html.unescape(re.sub(r'\s+', ' ', label)).strip()
            absolute=urllib.parse.urljoin(base_url, href)
            parts=urllib.parse.urlsplit(absolute)
            pairs=urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if not label:
                for k,v in pairs:
                    if k.lower()=='es_desc': label=v.strip(); break
            if not label: continue
            safe_query=urllib.parse.urlencode(pairs, doseq=True)
            safe_url=urllib.parse.urlunsplit((parts.scheme,parts.netloc,parts.path,safe_query,parts.fragment))
            key=(label.upper(),safe_url)
            if key not in seen:
                seen.add(key); links.append((label,safe_url))
        return links

    def fetch_market_averages(self, start_date, end_date=None, all_sales=True):
        """Récupère le marché au niveau métier le plus fin disponible.

        La première page est agrégée par espèce. Pour chaque espèce, on ouvre
        ES_DESC et on conserve chaque combinaison T/Q/P séparément.
        """
        start=_normalize_date(start_date); end=_normalize_date(end_date or start_date)
        site_url=_query_with_session('site.php', self.session_id)
        init_url=_query_with_session('prix_moyens.php', self.session_id)
        sep='&' if '?' in init_url else '?'
        init_url += sep + urllib.parse.urlencode({'init':'1'})
        init_response, init_payload=self._request(init_url, referer=site_url)
        init_text=_decode_response(init_response, init_payload)
        action, defaults=_purchase_form_details(init_text)
        post_url=urllib.parse.urljoin(init_response.geturl(), html.unescape(action)) if action else _query_with_session('prix_moyens.php', self.session_id)
        data=dict(defaults); data.update({'DEBUT':start,'FIN':end,'vente':'oui' if all_sales else 'non','submitted':'Valider','DATE':'1'})
        response,payload=self._request(post_url,data,referer=init_response.geturl())
        overview=_decode_response(response,payload)
        species_links=self._market_species_links(overview, response.geturl())
        if not species_links:
            return []
        rows=[]
        for species_name, detail_url in species_links:
            detail_response,detail_payload=self._request(detail_url,referer=response.geturl())
            detail_text=_decode_response(detail_response,detail_payload)
            detail_rows=_html_market_average_rows(detail_text,start)
            for r in detail_rows:
                # Ne jamais réinjecter une ligne agrégée dans la mémoire détaillée.
                if not (str(r.get('taille','')).strip() or str(r.get('qualite','')).strip() or str(r.get('presentation','')).strip()):
                    continue
                rows.append(r)
        return rows

    def diagnostic_market_averages(self, market_date):
        """Récupère UNE journée et conserve la réponse HTML brute pour diagnostic.

        Aucun identifiant/mot de passe n'est écrit dans le fichier. Le PHPSESSID
        présent dans les liens est masqué avant sauvegarde.
        """
        start=_normalize_date(market_date)
        site_url=_query_with_session('site.php', self.session_id)
        init_url=_query_with_session('prix_moyens.php', self.session_id)
        sep='&' if '?' in init_url else '?'
        init_url += sep + urllib.parse.urlencode({'init':'1'})
        init_response, init_payload=self._request(init_url, referer=site_url)
        init_text=_decode_response(init_response, init_payload)
        action, defaults=_purchase_form_details(init_text)
        post_url=urllib.parse.urljoin(init_response.geturl(), html.unescape(action)) if action else _query_with_session('prix_moyens.php', self.session_id)
        data=dict(defaults); data.update({'DEBUT':start,'FIN':start,'vente':'oui','submitted':'Valider','DATE':'1'})
        response,payload=self._request(post_url,data,referer=init_response.geturl())
        text=_decode_response(response,payload)
        safe=_sanitize_diagnostic(text)
        rows=_html_market_average_rows(text,start)
        parser=_TableParser(); parser.feed(text)
        return safe, rows, parser.rows

    def diagnostic_market_species_detail(self, market_date, species=None):
        """Diagnostic du 2e niveau : ouvre le lien d'une espèce depuis Prix moyens.

        On commence par charger la journée demandée, puis on suit exactement le lien
        ES_DESC fourni par le portail. Si ``species`` est absent, on choisit en
        priorité une espèce dont le nom contient BAR, sinon la première disponible.
        La réponse est expurgée du PHPSESSID avant affichage/copie.
        """
        start=_normalize_date(market_date)
        site_url=_query_with_session('site.php', self.session_id)
        init_url=_query_with_session('prix_moyens.php', self.session_id)
        sep='&' if '?' in init_url else '?'
        init_url += sep + urllib.parse.urlencode({'init':'1'})
        init_response, init_payload=self._request(init_url, referer=site_url)
        init_text=_decode_response(init_response, init_payload)
        action, defaults=_purchase_form_details(init_text)
        post_url=urllib.parse.urljoin(init_response.geturl(), html.unescape(action)) if action else _query_with_session('prix_moyens.php', self.session_id)
        data=dict(defaults); data.update({'DEBUT':start,'FIN':start,'vente':'oui','submitted':'Valider','DATE':'1'})
        response,payload=self._request(post_url,data,referer=init_response.geturl())
        overview=_decode_response(response,payload)

        # Liens réels d'espèces fournis par la page. Le vieux portail peut
        # renvoyer des attributs/entités HTML sous plusieurs formes : on extrait
        # d'abord tous les <a href=...>, puis on filtre sur ES_DESC.
        links=[]
        anchor_re = re.compile(r'''<a\b[^>]*\bhref\s*=\s*(["'])(.*?)\1[^>]*>(.*?)</a>''', re.I | re.S)
        for m in anchor_re.finditer(overview):
            href = html.unescape(m.group(2)).strip()
            if 'prix_moyens.php' not in href.lower() or 'es_desc=' not in href.lower():
                continue
            label = re.sub(r'<[^>]+>', ' ', m.group(3))
            label = html.unescape(re.sub(r'\s+', ' ', label)).strip()
            if not label:
                # Repli : récupère directement ES_DESC dans l'URL.
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query, keep_blank_values=True)
                label = (qs.get('ES_DESC') or qs.get('es_desc') or [''])[0].strip()
            if label:
                links.append((label, href))

        # Dernier repli pour ce portail ancien : ES_DESC peut exister dans un href
        # que le HTML rend imparfaitement. On récupère alors l'URL brute.
        if not links:
            for m in re.finditer(r'''href\s*=\s*(["'])([^"']*ES_DESC=[^"']+)\1''', overview, re.I):
                href = html.unescape(m.group(2)).strip()
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query, keep_blank_values=True)
                label = (qs.get('ES_DESC') or qs.get('es_desc') or [''])[0].strip()
                if label:
                    links.append((label, href))
        if not links:
            raise CrieeError("Aucun lien d'espèce trouvé dans Prix moyens pour cette journée.")

        chosen=None
        if species:
            wanted=species.strip().upper()
            chosen=next(((n,h) for n,h in links if wanted in n.upper()),None)
        if chosen is None:
            chosen=next(((n,h) for n,h in links if 'BAR' in n.upper()),None)
        if chosen is None:
            chosen=links[0]

        name,href=chosen
        # Le portail laisse des espaces bruts dans ES_DESC (ex. "CRABE TOURTEAU                " ).
        # requests/urllib refusent une URL contenant ces caractères de contrôle.
        # On reconstruit donc proprement la query string en percent-encoding chaque valeur.
        absolute_url=urllib.parse.urljoin(response.geturl(), href)
        parts=urllib.parse.urlsplit(absolute_url)
        query_pairs=urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        safe_query=urllib.parse.urlencode(query_pairs, doseq=True)
        detail_url=urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, safe_query, parts.fragment))
        detail_response,detail_payload=self._request(detail_url,referer=response.geturl())
        detail_text=_decode_response(detail_response,detail_payload)
        parser=_TableParser(); parser.feed(detail_text)
        return name, _sanitize_diagnostic(detail_url), _sanitize_diagnostic(detail_text), parser.rows, [n for n,_ in links]

    def fetch_sale_catalog(self):
        """Lit le Catalogue de vente courant.

        Le portail Agisoft utilise la page ``liste_bateaux_vente.php`` pour le
        catalogue (même moteur déployé sur d'autres criées). On attaque donc
        d'abord directement cette page dans LA session authentifiée, puis on
        reproduit le formulaire Date / Toutes les ventes / Valider. La recherche
        générique dans les liens reste un secours, jamais le chemin principal.
        """
        site_url = _query_with_session('site.php', self.session_id)

        def add_sid(url):
            parts=urllib.parse.urlsplit(url)
            pairs=urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
            if self.session_id and not any(k.upper()=='PHPSESSID' for k,_ in pairs):
                pairs.append(('PHPSESSID', self.session_id))
            return urllib.parse.urlunsplit((parts.scheme,parts.netloc,parts.path,urllib.parse.urlencode(pairs,doseq=True),parts.fragment))

        def submit_catalog_form(text, response_url):
            fp=_FormsParser(); fp.feed(text or '')
            today=datetime.now().strftime('%d/%m/%Y')
            for form in fp.forms:
                inputs=form.get('inputs',[])
                names={str(i.get('name','') or '').strip().casefold() for i in inputs}
                # Capture le formulaire vu dans Chrome : Date + Toutes les ventes + Valider.
                if 'date' not in names and 'catalogue de vente' not in _strip_accents(text):
                    continue
                values={}
                submit_name=''
                for item in inputs:
                    name=str(item.get('name','') or '').strip()
                    if not name: continue
                    typ=str(item.get('type','text') or 'text').lower()
                    if typ in ('button','reset','file','image'): continue
                    if typ in ('radio','checkbox') and not item.get('checked'): continue
                    if typ=='submit':
                        submit_name=name
                    values[name]=item.get('value','')
                # La date visible doit toujours être celle du jour de surveillance.
                for k in list(values):
                    if k.casefold()=='date': values[k]=today
                if not any(k.casefold()=='date' for k in values): values['DATE']=today
                # Sur le formulaire visible, « Toutes les ventes : Oui » est coché.
                # On conserve la valeur exacte détectée ; sinon on tente la convention du portail.
                radio_names=[str(i.get('name','') or '') for i in inputs if str(i.get('type','')).lower()=='radio']
                if radio_names and not any(n in values for n in radio_names):
                    values[radio_names[0]]='oui'
                if submit_name and not values.get(submit_name): values[submit_name]='Valider'
                elif not submit_name: values.setdefault('submitted','Valider')
                action=html.unescape(form.get('action','') or '')
                target=add_sid(urllib.parse.urljoin(response_url, action or response_url))
                method=str(form.get('method','get') or 'get').lower()
                if method=='post':
                    rr,pp=self._request(target, values, referer=response_url)
                else:
                    parts=urllib.parse.urlsplit(target)
                    pairs=urllib.parse.parse_qsl(parts.query,keep_blank_values=True)+list(values.items())
                    target=urllib.parse.urlunsplit((parts.scheme,parts.netloc,parts.path,urllib.parse.urlencode(pairs,doseq=True),''))
                    rr,pp=self._request(target, referer=response_url)
                tt=_decode_response(rr,pp)
                rows=_html_sale_catalog_rows(tt)
                if rows: return rows, rr, pp
            return [], None, b''

        attempts=[]
        # Endpoint réel du module « Catalogue de vente » du portail Agisoft.
        direct=_query_with_session('liste_bateaux_vente.php', self.session_id)
        direct += ('&' if '?' in direct else '?') + urllib.parse.urlencode({'init':'1'})
        attempts.append(direct)

        # Secours : récupère les hrefs de la session au cas où La Rochelle utilise un alias.
        site_resp,site_payload=self._request(site_url, referer=LOGIN_URL)
        site_text=_decode_response(site_resp,site_payload)
        for m in re.finditer(r'<a\b[^>]*\bhref\s*=\s*(["\'])(.*?)\1[^>]*>(.*?)</a>', site_text or '', re.I|re.S):
            href=html.unescape(m.group(2)).strip()
            label=_strip_accents(re.sub(r'<[^>]+>',' ',html.unescape(m.group(3))))
            low=href.casefold()
            if 'catalogue de vente' in label or ('vente' in low and '.php' in low):
                u=add_sid(urllib.parse.urljoin(site_resp.geturl(),href))
                if u not in attempts: attempts.append(u)

        diagnostics=[]
        last_resp,last_payload=site_resp,site_payload
        for url in attempts:
            try:
                r,payload=self._request(url, referer=site_resp.geturl())
                last_resp,last_payload=r,payload
                txt=_decode_response(r,payload)
                rows=_html_sale_catalog_rows(txt)
                diagnostics.append({'url':_sanitize_diagnostic(url),'bytes':len(payload),'rows_get':len(rows)})
                if rows: return rows
                rows,rr,pp=submit_catalog_form(txt,r.geturl())
                diagnostics[-1]['rows_after_validation']=len(rows)
                if rows: return rows
                if rr is not None: last_resp,last_payload=rr,pp
            except Exception as exc:
                diagnostics.append({'url':_sanitize_diagnostic(url),'error':str(exc)[:180]})

        diagnostic=self._write_diagnostic('catalogue_vente_direct_echec',last_resp,last_payload,{'attempts':diagnostics})
        msg="Le Catalogue de vente n'a pas renvoyé de lots après ouverture directe de liste_bateaux_vente.php et validation du formulaire."
        if diagnostic: msg += f"\n\nDiagnostic créé :\n{diagnostic}"
        raise CrieeError(msg)

    def fetch_purchases(self, start_date, end_date=None):
        start = _normalize_date(start_date)
        end = _normalize_date(end_date or start_date)

        site_url = _query_with_session('site.php', self.session_id)
        accueil_url = _query_with_session('accueil.php', self.session_id)
        accueil_sep = '&' if '?' in accueil_url else '?'
        accueil_url += accueil_sep + urllib.parse.urlencode({'init': '1'})
        try:
            self._request(accueil_url, referer=site_url)
        except CrieeError:
            pass

        # Utilise d'abord le lien exact fourni par le portail authentifié. C'est plus
        # fidèle que de reconstruire nous-mêmes l'URL d'un site PHP aussi ancien.
        if self.purchases_href:
            init_url = urllib.parse.urljoin(site_url, html.unescape(self.purchases_href))
        else:
            base_url = _query_with_session('achats_ventes.php', self.session_id)
            init_sep = '&' if '?' in base_url else '?'
            init_url = base_url + init_sep + urllib.parse.urlencode({'retour': '0', 'init': '1'})

        init_response, init_payload = self._request(init_url, referer=accueil_url)
        init_text = _decode_response(init_response, init_payload)
        init_final_url = init_response.geturl()

        # Le formulaire peut avoir une action légèrement différente selon la session.
        # Surtout, il contient des champs cachés indispensables (CR_CODE=LR, DATE=1,
        # etc.) que Chrome envoie automatiquement. On les lit au lieu de coder une
        # version incomplète du POST.
        form_action, form_defaults = _purchase_form_details(init_text)
        if form_action:
            exact_post_url = urllib.parse.urljoin(init_final_url, html.unescape(form_action))
        else:
            exact_post_url = _query_with_session('achats_ventes.php', self.session_id)

        base_url = _query_with_session('achats_ventes.php', self.session_id)
        form_data = dict(form_defaults)
        form_data.update({'DEBUT': start, 'FIN': end, 'vente': 'oui'})
        # Le bouton Valider est un input submit nommé ``submitted`` sur ce portail.
        # Si une variante de page ne l'a pas été détecté, on reproduit tout de même
        # le clic du navigateur.
        form_data.setdefault('submitted', 'Valider')
        attempts = []
        for candidate in (exact_post_url, base_url, init_url):
            if candidate and candidate not in [u for u, _ in attempts]:
                attempts.append((candidate, init_final_url))

        page_text = ''
        response = None
        payload = b''
        attempt_info = []
        for post_url, referer in attempts:
            response, payload = self._request(post_url, form_data, referer=referer)
            page_text = _decode_response(response, payload)
            csv_href = _extract_href(page_text, 'download.php')
            html_rows = _html_purchase_rows(page_text)
            attempt_info.append({
                'post_url': _sanitize_diagnostic(post_url),
                'final_url': _sanitize_diagnostic(response.geturl()),
                'bytes': len(payload),
                'csv_link': bool(csv_href),
                'html_rows': len(html_rows),
                'purchase_form_action': _sanitize_diagnostic(form_action),
                'form_fields': sorted(str(k) for k in form_data.keys()),
            })
            if csv_href or html_rows:
                break
            # Réinitialise la page comme le ferait un nouveau clic sur « Mes achats ».
            init_response, init_payload = self._request(init_url, referer=accueil_url)
            init_text = _decode_response(init_response, init_payload)
            init_final_url = init_response.geturl()

        normalized_page = _strip_accents(page_text)
        csv_href = _extract_href(page_text, 'download.php')
        html_rows = _html_purchase_rows(page_text)

        # Mode de secours très utile sur ce vieux portail : si le tableau HTML est
        # bien présent mais que download.php n'a pas été généré, on importe directement
        # les valeurs du tableau (dont nom latin / zone / engin).
        if html_rows and not csv_href:
            rows = _html_rows_to_rows(html_rows, start)
            missing_latin = [r.get('espece', '') for r in rows if not r.get('latin')]
            if rows and not missing_latin:
                return SyncResult(rows, '', start, end)

        if not csv_href:
            diagnostic = self._write_diagnostic(
                'achats_sans_export', response, payload,
                notes={'attempts': attempt_info, 'start': start, 'end': end,
                       'init_url': _sanitize_diagnostic(init_url),
                       'exact_post_url': _sanitize_diagnostic(exact_post_url)}
            )
            if 'login' in normalized_page and 'password' in normalized_page:
                msg = "La session Criée n'est plus connectée. Relancez « Tester la connexion » puis réessayez."
            elif 'date de debut' in normalized_page or 'mes achats' in normalized_page:
                msg = (
                    "La connexion est bien ouverte, mais le portail n'a pas renvoyé le tableau des achats à l'application. "
                    "J'ai créé automatiquement un diagnostic sans mot de passe ni identifiant de session."
                )
            else:
                msg = "La page des achats n'a pas été reconnue par le connecteur."
            if diagnostic:
                msg += f"\n\nEnvoie-moi ce fichier :\n{diagnostic}"
            raise CrieeError(msg)

        url = response.geturl() if response is not None else base_url
        csv_url = urllib.parse.urljoin(url, csv_href)
        csv_response, csv_payload = self._request(csv_url, referer=url)
        rows = _csv_to_rows(csv_payload, html_rows)

        missing_latin = [r.get('espece', '') for r in rows if not r.get('latin')]
        if rows and missing_latin:
            # Le CSV de La Rochelle ne transporte pas le nom latin. Quand le vieux
            # portail ne nous renvoie pas correctement cette cellule dans le HTML,
            # on utilise automatiquement son propre PDF « imprimer tabulaire ».
            print_href = _extract_href(page_text, 'imprimer_tabulaire.php')
            if print_href:
                try:
                    print_url = urllib.parse.urljoin(url, print_href)
                    _print_response, print_payload = self._request(print_url, referer=url)
                    latin_map = _latin_from_print_pdf(print_payload, rows)
                    _apply_latin_fallback(rows, latin_map)
                except Exception:
                    pass
            missing_latin = [r.get('espece', '') for r in rows if not r.get('latin')]

        if rows and missing_latin:
            diagnostic = self._write_diagnostic(
                'nom_latin_introuvable', response, payload,
                notes={'start': start, 'end': end, 'missing_latin': missing_latin[:10],
                       'print_link_found': bool(_extract_href(page_text, 'imprimer_tabulaire.php')),
                       'html_rows': len(html_rows), 'csv_rows': len(rows)}
            )
            names = ', '.join(missing_latin[:4])
            more = '…' if len(missing_latin) > 4 else ''
            msg = f"Nom latin introuvable pour {names}{more}. Import annulé pour conserver une traçabilité complète."
            if diagnostic:
                msg += f"\n\nEnvoie-moi ce fichier :\n{diagnostic}"
            raise CrieeError(msg)

        filename = Path(urllib.parse.urlparse(csv_response.geturl()).path).name
        if not filename:
            m = re.search(r'file=([^&]+\.csv)', csv_href, re.I)
            filename = urllib.parse.unquote(m.group(1)) if m else 'achats.csv'
        return SyncResult(rows, filename, start, end)


def open_settings_dialog(parent, on_saved=None):
    """Fenêtre de configuration des identifiants Criée."""
    import tkinter as tk
    from tkinter import ttk, messagebox

    username, stored_password = load_credentials()
    win = tk.Toplevel(parent)
    win.title('Connexion Criée de La Rochelle')
    win.geometry('680x440')
    win.transient(parent)
    win.grab_set()
    body = ttk.Frame(win, padding=26); body.pack(fill='both', expand=True)
    ttk.Label(body, text='Criée de La Rochelle', font=('Segoe UI', 14, 'bold')).grid(row=0, column=0, columnspan=2, sticky='w')
    ttk.Label(body, text="Les identifiants restent sur ce PC. Le mot de passe mémorisé est stocké dans le gestionnaire sécurisé de Windows.", wraplength=610).grid(row=1, column=0, columnspan=2, sticky='w', pady=(5, 16))
    user_var = tk.StringVar(value=username)
    pass_var = tk.StringVar(value=stored_password)
    remember_var = tk.BooleanVar(value=_read_settings().get('remember_password', True))
    status_var = tk.StringVar(value='')
    ttk.Label(body, text='Identifiant').grid(row=2, column=0, sticky='w', pady=7)
    user_entry = ttk.Entry(body, textvariable=user_var, width=36); user_entry.grid(row=2, column=1, sticky='ew', pady=7)
    ttk.Label(body, text='Mot de passe').grid(row=3, column=0, sticky='w', pady=7)
    pass_entry = ttk.Entry(body, textvariable=pass_var, width=36, show='•'); pass_entry.grid(row=3, column=1, sticky='ew', pady=7)
    ttk.Checkbutton(body, text='Mémoriser le mot de passe de façon sécurisée sur ce PC', variable=remember_var).grid(row=4, column=0, columnspan=2, sticky='w', pady=(8, 4))
    ttk.Label(body, textvariable=status_var).grid(row=5, column=0, columnspan=2, sticky='w', pady=(6, 10))
    body.columnconfigure(1, weight=1)

    buttons = ttk.Frame(body); buttons.grid(row=6, column=0, columnspan=2, sticky='ew', pady=(8, 0))
    def do_test():
        if not user_var.get().strip() or not pass_var.get():
            return messagebox.showwarning('Connexion Criée', "Saisissez l'identifiant et le mot de passe.", parent=win)
        status_var.set('Test de connexion en cours…'); win.update_idletasks()
        try:
            CrieeLaRochelleClient().login(user_var.get(), pass_var.get())
            status_var.set('✓ Connexion réussie à la Criée de La Rochelle.')
        except Exception as exc:
            status_var.set('Connexion impossible.')
            messagebox.showerror('Connexion Criée', str(exc), parent=win)
    def do_save():
        try:
            save_credentials(user_var.get(), pass_var.get(), remember_var.get())
            if on_saved:
                on_saved()
            messagebox.showinfo('Connexion Criée', 'Réglages enregistrés.', parent=win)
            win.destroy()
        except Exception as exc:
            messagebox.showerror('Connexion Criée', str(exc), parent=win)
    ttk.Button(buttons, text='Tester la connexion', command=do_test).pack(side='left')
    ttk.Button(buttons, text='Annuler', command=win.destroy).pack(side='right', padx=(8, 0))
    ttk.Button(buttons, text='Enregistrer', command=do_save).pack(side='right')
    user_entry.focus_set()
    return win
