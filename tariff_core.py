"""Fonctions extraites sans modification de V4.12.10 ; régénérer depuis le PC lors d’une évolution métier."""
import math,re
SOURCE_ORDER={'MERICQ': 0, 'CRIÉE LA ROCHELLE': 1, 'CRIÉE SABLES': 2, 'CRIÉE': 3, 'INCONNU': 9}

def fnum(s):
    if isinstance(s, (int, float)): return float(s)
    s = str(s).strip().replace(' ', '').replace(',', '.')
    if s in {'', '-'}: return 0.0
    try: return float(s)
    except Exception: return 0.0

def fmt(x): return f'{float(x):.2f}'.replace('.', ',') + ' €'

def round_90(x):
    return max(0.0, math.ceil(float(x) + 0.10 - 1e-9) - 0.10)

def clean_text(value): return re.sub(r'\s+', ' ', str(value or '').strip())

def normalize_species(name, rules):
    n = clean_text(name).upper()
    return rules.get('regroupements', {}).get(n, n)

def row_fee(source, rules):
    normalized=clean_text(source).upper()
    with_fee={clean_text(x).upper() for x in rules.get('fournisseurs_avec_frais_criee', ['CRIÉE LA ROCHELLE','CRIÉE SABLES','CRIÉE LES SABLES'])}
    aliases={'CRIÉE LES SABLES':'CRIÉE SABLES','CRIEE LES SABLES':'CRIÉE SABLES','CRIEE SABLES':'CRIÉE SABLES','CRIEE LA ROCHELLE':'CRIÉE LA ROCHELLE'}
    normalized=aliases.get(normalized,normalized)
    with_fee={aliases.get(x,x) for x in with_fee}
    return rules.get('frais_criee',0.0) if normalized in with_fee else 0.0

def join_unique(values, separator=' / '):
    out = []
    for v in values:
        v = clean_text(v)
        if v and v not in out: out.append(v)
    return separator.join(out)

def coefficient_for(espece, taille, rules):
    e = espece.upper(); t = clean_text(taille)
    for rule in rules.get('coefficients_perte_taille', []):
        if e == rule.get('espece','').upper() and t.startswith(str(rule.get('taille_commence_par',''))):
            return float(rule['coefficient']), rule.get('libelle', f"x{rule['coefficient']}")
    coef = float(rules.get('coefficients_perte', {}).get(e, 1.0))
    return coef, ('Standard' if coef == 1.0 else f'Perte x{str(coef).replace(".", ",")}')

def is_excluded_product(name, rules):
    """Exclusion par mot ou expression, sans tenir compte des accents/casse approximative."""
    n = clean_text(name).upper()
    for item in rules.get('exclusions_produits', []):
        token = clean_text(item).upper()
        if token and token in n:
            return True
    return False

def override_key(source, espece, taille):
    return f"{clean_text(source).upper()}|{clean_text(espece).upper()}|{clean_text(taille).upper()}"

def calculate_prices(base_ht, source, espece, taille, rules, coefficient_override=None):
    effective = float(base_ht) * (1 + row_fee(source, rules)) * (1 + rules['tva'])
    if coefficient_override is not None and fnum(coefficient_override)>0:
        coef=fnum(coefficient_override)
        label=f'Perte x{str(coef).replace(".", ",")}'
    else:
        coef, label = coefficient_for(espece, taille, rules)
    vente = [float(x) for x in rules['coefficients_vente']]
    prices = [round_90(effective * coef * c) for c in vente]
    return effective, coef, label, prices

def consolidate_and_calculate(raw_rows, rules, purchase_overrides=None):
    purchase_overrides = purchase_overrides or {}
    grouped = {}
    for idx, r in enumerate(raw_rows):
        species = normalize_species(r.get('espece',''), rules)
        if is_excluded_product(species, rules):
            continue
        taille = clean_text(r.get('taille',''))
        source = r.get('source','CRIÉE')
        key = (source, species, taille)
        q = fnum(r.get('quantite',0)); ht = fnum(r.get('prix_achat',0))
        g = grouped.setdefault(key, {'source':source,'espece':species,'taille':taille,'quantite':0.0,'ht_total':0.0,
                                     'latins':[],'zones':[],'engins':[],'coefficient_overrides':[],'first_index':idx})
        g['quantite'] += q; g['ht_total'] += ht * q
        g['latins'].append(r.get('latin','')); g['zones'].append(r.get('zone','')); g['engins'].append(r.get('engin',''))
        if fnum(r.get('coefficient_perte',0))>0:g['coefficient_overrides'].append(fnum(r.get('coefficient_perte')))
    final = []
    for g in grouped.values():
        base_ht = g['ht_total'] / g['quantite'] if g['quantite'] else 0.0
        key = override_key(g['source'], g['espece'], g['taille'])
        if key in purchase_overrides:
            base_ht = fnum(purchase_overrides[key])
        coefficient_override=g['coefficient_overrides'][-1] if g['coefficient_overrides'] else None
        effective, coef, label, prices = calculate_prices(base_ht, g['source'], g['espece'], g['taille'], rules, coefficient_override)
        final.append({'source':g['source'], 'espece':g['espece'], 'latin':join_unique(g['latins']),
                      'taille':g['taille'],'quantite':g['quantite'],'prix_achat_ht':base_ht,
                      'prix_ttc_frais':effective,'coefficient_perte':coef,'regle':label,
                      'prix1':prices[0],'prix2':prices[1],'prix3':prices[2],
                      'zone':join_unique(g['zones']), 'engin':join_unique(g['engins']), '_first_index':g['first_index']})
    return sorted(final, key=lambda x: (SOURCE_ORDER.get(x['source'], 8), x.get('_first_index', 0)))
