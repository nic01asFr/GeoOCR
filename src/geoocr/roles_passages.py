"""Role de chaque passage dans son document : ce que la partie de texte fait (enoncer, citer, signer, lister...).

Le role conditionne tout ce qui suit : un lieu cite dans une bibliographie ou un bloc auteur n'est pas un lieu du document, une rue
citee dans les visas d'un arrete n'est pas la rue reglementee. Regles declarees (regle roles_passages), lues dans cet ordre :
  1. genre du document (arrete ou rapport) d'apres ses titres et ses premiers passages ;
  2. pour un arrete : visas, considerants, dispositif (a partir de « ARRETE » ou « Article 1 »), signature ;
  3. pour un rapport : region ouverte par un titre de section declare (sommaire, bibliographie, annexes...), bornee a la section
     suivante de contenu ou a une longueur maximale ;
  4. motifs du passage lui-meme (bloc auteur, citation, legende, points de conduite d'un sommaire), qui l'emportent sur la region
     quand ils sont assez denses ;
  5. sinon : corps (rapport) ou dispositif / preambule (arrete).
"""
from . import espaces as ES
import re, collections


def _c(motifs):
    return [re.compile(m, re.I) for m in motifs]


class Roles:
    def __init__(self, R):
        self.R = R
        self.titres = [(role, re.compile(m, re.I), int(lmax)) for role, m, lmax in R["titres_de_section"]]
        self.contenu = re.compile(R["titre_de_contenu"], re.I)
        self.motifs = {role: (_c(d["motifs"]), int(d["seuil"]), int(d.get("longueur_max") or 10 ** 9), float(d.get("densite_min") or 0),
                              ([re.compile(m) for m in d["alternative"]["motifs"]], int(d["alternative"]["seuil"])) if d.get("alternative") else None)
                       for role, d in R["motifs_du_passage"].items()}
        self.ordre_motifs = list(R["motifs_du_passage"])
        self.genre_arrete = re.compile(R["genres"]["arrete"]["indice"], re.I)
        A = R["genres"]["arrete"]
        self.a_vu = re.compile(A["visa"], re.I); self.a_cons = re.compile(A["considerant"], re.I)
        self.a_disp = re.compile(A["debut_dispositif"])  # casse respectee : « ARRETE » n'est pas « arrete »; self.a_sign = re.compile(A["signature"], re.I)

    def genre(self, titre, debut_texte):
        return "arrete" if self.genre_arrete.search(f"{titre or ''}\n{debut_texte or ''}") else "rapport"

    def motif(self, texte):
        """Role suggere par le texte du passage lui-meme (le premier role dont le seuil d'occurrences est atteint)."""
        for role in self.ordre_motifs:
            ms, seuil, lmax, dmin, alt = self.motifs[role]
            if len(texte) > lmax: continue
            if alt and sum(len(m.findall(texte)) for m in alt[0]) >= alt[1]:
                return role, -1
            n = sum(len(m.findall(texte)) for m in ms)
            if n >= seuil and 100.0 * n / max(1, len(texte)) >= dmin:
                return role, n
        return None, 0

    def document(self, titre, passages, sections):
        """passages : [(rowid, page, texte)] dans l'ordre ; sections : [(page, titre)] dans l'ordre.
        -> [(rowid, role, origine, indice)] ; origine dit quelle regle a decide (genre, region, motif, defaut)."""
        g = self.genre(titre, " ".join(t for _r, _p, t in passages[:3])[:3000])
        out = []
        if g == "arrete":
            etat = "preambule"
            for rid, _page, t in passages:
                s = " ".join(str(t).split())
                if self.a_disp.search(s) and etat in ("preambule", "visas", "considerants"):
                    etat = "dispositif"
                if etat != "dispositif":
                    role = "visas" if self.a_vu.search(s) else ("considerants" if self.a_cons.search(s) else etat)
                    etat = role if role in ("visas", "considerants") else etat
                else:
                    role = "signature" if self.a_sign.search(s) else "dispositif"
                out.append((rid, role, "genre:arrete", ""))
            return g, out
        # rapport : regions ouvertes par des titres declares
        bornes = []  # (page_debut, page_fin, role, titre)
        secs = [(int(p), " ".join(str(t or "").split())) for p, t in sections if p is not None]
        for i, (p, t) in enumerate(secs):
            role = next(((r, l) for r, m, l in self.titres if m.search(t)), None)
            if not role: continue
            fin = p + role[1] - 1
            for p2, t2 in secs[i + 1:]:
                if p2 > p and self.contenu.search(t2) and not any(m.search(t2) for _r, m, _l in self.titres):
                    fin = min(fin, p2 - 1); break
            bornes.append((p, max(p, fin), role[0], t))
        for rid, page, t in passages:
            s = " ".join(str(t).split())
            reg = next(((r, ti) for a, b, r, ti in bornes if page is not None and a <= int(page) <= b), None)
            m, n = self.motif(s)
            if m and (reg is None or self.R["motif_prime_sur_region"].get(reg[0], False)):
                out.append((rid, m, "motif", str(n)))
            elif reg:
                out.append((rid, reg[0], "region", reg[1][:80]))
            else:
                out.append((rid, "corps", "defaut", ""))
        return g, out


def compiler(R, journal=print):
    """Tous les passages du corpus -> table (passage, livrable_id, genre, role, origine, indice[, methode]).

    Un corpus peut declarer, dans chunks, le role d'un passage (colonne role : figure pour les textes d'une carte lus par la
    vision) et la methode qui a extrait son texte (colonne methode) : un role declare parmi ceux de la regle role_declare
    prime (origine corpus) ; la methode est gardee pour le controle des codes lus par un service (c.geofacts)."""
    import sys
    import duckdb, pandas as pd
    from . import normalisation as V
    ro = Roles(R)
    con = duckdb.connect(ES.base_corpus(), read_only=True)
    titres = dict(con.execute("select id, titre from livrables").fetchall())
    S = collections.defaultdict(list)
    for lid, p, t in con.execute("select livrable_id, page_debut, titre from sections order by livrable_id, ordre").fetchall():
        S[str(lid)].append((p, t))
    colonnes = {c for (c,) in con.execute("select column_name from information_schema.columns where table_name = 'chunks'").fetchall()}
    declares = set((R.get("role_declare") or {}).get("roles") or [])
    role_c = "role" if "role" in colonnes and declares else "null"
    meth_c = "methode" if "methode" in colonnes else "null"
    role_d, meth_d = {}, {}
    rows, cur, lot = [], None, []
    def vider():
        if not lot: return
        g, res = ro.document(titres.get(cur), lot, S.get(cur, []))
        rows.extend((rid, cur, g, role_d[rid], "corpus", "") if role_d.get(rid) in declares else (rid, cur, g, r, o, i)
                    for rid, r, o, i in res)
    for rid, lid, page, t, rd, md in con.execute(f"select rowid, livrable_id, page, text, {role_c}, {meth_c} from chunks "
                                                 "order by livrable_id, rowid").fetchall():
        lid = str(lid)
        if rd: role_d[int(rid)] = rd
        if md: meth_d[int(rid)] = md
        if lid != cur:
            vider(); cur, lot = lid, []
        lot.append((int(rid), page, str(t or "")))
    vider()
    con.close()
    X = pd.DataFrame(rows, columns=["passage", "livrable_id", "genre", "role", "origine", "indice"])
    if meth_d:
        X["methode"] = X.passage.map(meth_d)
    journal(f"  roles : {X.role.value_counts().to_dict()}")
    return X
