"""Couche texte d'un PDF : texte de chaque page, signets, dimensions, surfaces d'images et position des mots.

- Le texte de chaque page est celui de pypdf, que le moteur lit depuis le pilote : un PDF a couche texte rend donc les
  memes passages qu'avant l'ingestion.
- pdfminer.six ne sert qu'a situer : la position de chaque caractere, les dimensions de la page et les images qu'elle
  porte. Chaque mot du texte de pypdf recoit le cadre des caracteres de pdfminer qui lui correspondent (alignement des
  mots, puis des caracteres dans les ecarts) ; un mot que l'alignement ne retrouve pas garde un cadre vide, jamais invente.
- Cadres : [x0, y0, x1, y1] en points, origine en haut a gauche de la page, y vers le bas (comme une image de la page).
"""
import collections
import difflib
import unicodedata

A4 = 595.0 * 842.0          # surface d'une page A4 en points carres


def textes(chemin):
    """Texte de chaque page (pypdf)."""
    from pypdf import PdfReader
    return [p.extract_text() or "" for p in PdfReader(str(chemin)).pages]


def sections(chemin):
    """Signets du PDF : [(titre, page_debut, niveau)] dans l'ordre (aucun si le PDF n'en a pas)."""
    from pypdf import PdfReader
    r, out = PdfReader(str(chemin)), []

    def parcourir(items, niveau):
        for it in items:
            if isinstance(it, list):
                parcourir(it, niveau + 1)
                continue
            try:
                out.append((str(it.title), r.get_destination_page_number(it) + 1, niveau))
            except Exception:
                pass
    try:
        parcourir(r.outline, 1)
    except Exception:
        return []
    return out


def dimensions(chemin):
    """[(largeur, hauteur)] de chaque page en points (pypdf, boite visible de la page)."""
    from pypdf import PdfReader
    out = []
    for p in PdfReader(str(chemin)).pages:
        b = p.cropbox if p.cropbox is not None else p.mediabox
        out.append((round(float(b.width), 1), round(float(b.height), 1)))
    return out


def _cadre(x0, y0, x1, y1, hauteur):
    return [round(x0, 1), round(hauteur - y1, 1), round(x1, 1), round(hauteur - y0, 1)]


def _union(a, b):
    if a is None: return list(b)
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def mise_en_page(chemin):
    """Par page : {largeur, hauteur, mots: [(texte, cadre)], couverture_images, traits}, lu par pdfminer.six.

    mots : les mots de pdfminer dans son ordre de lecture, cadre = union des cadres de leurs caracteres ;
    couverture_images : part de la page couverte par ses images (union des cadres) ; traits : nombre de traits vectoriels
    (lignes, courbes, rectangles), qui signalent un plan ou une carte dessines.
    Rend None si pdfminer ne lit pas le fichier : les positions manquent alors, le texte reste celui de pypdf."""
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LAParams, LTAnno, LTChar, LTCurve, LTFigure, LTImage, LTTextContainer
        from shapely.geometry import box
        from shapely.ops import unary_union
    except ImportError:
        return None
    out = []
    try:
        for page in extract_pages(str(chemin), laparams=LAParams()):
            x0p, y0p, x1p, y1p = page.bbox
            largeur, hauteur = x1p - x0p, y1p - y0p
            mots, courant, cadre, images, traits = [], [], None, [], 0

            def couper():
                nonlocal courant, cadre
                if courant:
                    mots.append(("".join(courant), cadre))
                courant, cadre = [], None

            def parcourir(o):
                nonlocal cadre, traits
                if isinstance(o, LTChar):
                    t = o.get_text()
                    if t.isspace():
                        couper()
                    else:
                        courant.append(t)
                        cadre = _union(cadre, _cadre(o.x0 - x0p, o.y0 - y0p, o.x1 - x0p, o.y1 - y0p, hauteur))
                    return
                if isinstance(o, LTAnno):
                    if o.get_text().isspace(): couper()
                    return
                if isinstance(o, LTImage):
                    images.append(box(max(o.x0, x0p), max(o.y0, y0p), min(o.x1, x1p), min(o.y1, y1p)))
                    return
                if isinstance(o, LTCurve):
                    traits += 1
                    return
                if isinstance(o, (LTTextContainer, LTFigure)) or hasattr(o, "__iter__"):
                    for x in o:
                        parcourir(x)
                    if isinstance(o, LTTextContainer): couper()

            for o in page:
                parcourir(o)
            couper()
            valides = [b for b in images if b.is_valid and b.area > 0]
            couverture = unary_union(valides).area / (largeur * hauteur) if valides and largeur * hauteur > 0 else 0.0
            out.append({"largeur": round(largeur, 1), "hauteur": round(hauteur, 1), "mots": mots,
                        "couverture_images": round(min(couverture, 1.0), 3), "traits": traits})
    except Exception:
        return None
    return out


def _norme(t):
    return unicodedata.normalize("NFKC", t)


def aligner(texte, mots_pdfminer):
    """(mots, cadres) : les mots de texte.split() et le cadre de chacun, pris aux mots de pdfminer qui leur correspondent.

    Alignement des mots normalises (NFKC) dans l'ordre du texte ; puis les mots restants ecrits autant de fois des deux cotes,
    de haut en bas (un tableau que l'un lit par lignes et l'autre par colonnes) ; dans ce qui reste d'un ecart (mot coupe,
    ligatures), alignement des caracteres. Un mot sans correspondant garde None."""
    mots = texte.split()
    cadres = [None] * len(mots)
    if not mots or not mots_pdfminer:
        return mots, cadres
    a = [_norme(m) for m in mots]
    b = [_norme(m) for m, _ in mots_pdfminer]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    ecarts, pris_a, pris_b = [], set(), set()
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                cadres[i1 + k] = mots_pdfminer[j1 + k][1]
            pris_a.update(range(i1, i2)); pris_b.update(range(j1, j2))
        elif op == "replace" and (i2 - i1) * (j2 - j1) <= 400:
            ecarts.append((i1, i2, j1, j2))
    restes = collections.defaultdict(lambda: ([], []))
    for i, m in enumerate(a):
        if i not in pris_a: restes[m][0].append(i)
    for j, m in enumerate(b):
        if j not in pris_b and mots_pdfminer[j][1] is not None: restes[m][1].append(j)
    for ia, jb in restes.values():
        if not ia or len(ia) != len(jb): continue
        for i, j in zip(ia, sorted(jb, key=lambda j: (round(mots_pdfminer[j][1][1]), mots_pdfminer[j][1][0]))):
            cadres[i] = mots_pdfminer[j][1]; pris_a.add(i); pris_b.add(j)
    for i1, i2, j1, j2 in ecarts:
        # caracteres de l'ecart : chaque caractere de pypdf prend le cadre du mot de pdfminer qui le porte
        ca = [(c, i) for i in range(i1, i2) if i not in pris_a for c in a[i]]
        cb = [(c, j) for j in range(j1, j2) if j not in pris_b for c in b[j]]
        if ca and cb:
            sc = difflib.SequenceMatcher(None, "".join(c for c, _ in ca), "".join(c for c, _ in cb), autojunk=False)
            for blk in sc.get_matching_blocks():
                for k in range(blk.size):
                    i, j = ca[blk.a + k][1], cb[blk.b + k][1]
                    if mots_pdfminer[j][1] is not None:
                        cadres[i] = _union(cadres[i], mots_pdfminer[j][1])
    return mots, cadres
