"""Client ServiceLlm (API compatible OpenAI, DINUM) pour geomind : embeddings et LLM, SANS repli vers un autre fournisseur.

Un vecteur n'a de sens que dans l'espace de son modele : si ServiceLlm echoue, on s'arrete (pas de bascule silencieuse vers un
autre modele de meme dimension). La cle est lue dans l'environnement (variable declaree), jamais ecrite ni affichee.
Quota : la cle peut etre partagee ; geomind tient son propre compteur journalier (cache/service_llm_quota.json) et
espace ses requetes (limite par minute declaree).
"""
import datetime, json, os, threading, time, urllib.error, urllib.request
from pathlib import Path

from .chemins import REG, PAQUET
QUOTA = REG / "cache" / "service_llm_quota.json"
AGENT = "geoocr/0.1"


class QuotaAtteint(RuntimeError):
    pass


class ServiceLlm:
    def __init__(self, decl):
        it = decl["interrogation"]
        self.base, self.env, self.lim, self.modeles = os.environ.get(it.get("base_env") or "") or it["base"], it["cle_env"], it["limites"], it["modeles"]
        self._dernier = 0.0
        self._verrou = threading.Lock()
        self.requetes = 0

    def _compter(self):
        """Compteur journalier (information) ; plafond seulement s'il est declare (par_jour)."""
        QUOTA.parent.mkdir(parents=True, exist_ok=True)
        q = json.load(open(QUOTA)) if QUOTA.exists() else {}
        jour = datetime.date.today().isoformat()
        if self.lim.get("par_jour") and q.get(jour, 0) >= self.lim["par_jour"]:
            raise QuotaAtteint(f"quota journalier geomind atteint ({self.lim['par_jour']} requetes)")
        q = {jour: q.get(jour, 0) + 1}
        json.dump(q, open(QUOTA, "w"))

    def _attendre(self):
        """Espacement global (tous fils confondus) : au plus par_minute requetes par minute."""
        with self._verrou:
            attente = 60.0 / self.lim["par_minute"] - (time.time() - self._dernier)
            if attente > 0: time.sleep(attente)
            self._dernier = time.time(); self.requetes += 1
            self._compter()

    def _post(self, chemin, corps, essais=4):
        cle = os.environ.get(self.env)
        if not cle: raise RuntimeError(f"variable {self.env} absente")
        if not self.base: raise RuntimeError("adresse du service absente")
        for k in range(essais):
            self._attendre()
            req = urllib.request.Request(self.base + chemin, data=json.dumps(corps).encode(), method="POST",
                                         headers={"Authorization": "Bearer " + cle, "Content-Type": "application/json", "User-Agent": AGENT})
            try:
                with urllib.request.urlopen(req, timeout=self.lim.get("delai_s", 120)) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and k < essais - 1:
                    time.sleep(10 * (k + 1)); continue
                raise RuntimeError(f"ServiceLlm {chemin} : HTTP {e.code} {e.read()[:200]!r}") from None

    def embeddings(self, textes):
        """Vecteurs de l'espace declare (modele, dimension verifiee) ; lots de taille declaree. -> (vecteurs, provenance)."""
        m = self.modeles["embeddings"]
        out = []
        for i in range(0, len(textes), m["lot"]):
            d = self._post("/embeddings", {"model": m["id"], "input": textes[i:i + m["lot"]]})
            vs = [x["embedding"] for x in sorted(d["data"], key=lambda x: x.get("index", 0))]
            if any(len(v) != m["dimension"] for v in vs):
                raise RuntimeError(f"dimension inattendue {len(vs[0])} (declaree {m['dimension']}) : espace refuse")
            out += vs
        return out, {"fournisseur": "service_llm", "modele": m["id"], "dimension": m["dimension"]}

    def rerank(self, requete, documents):
        """Scores de pertinence (reranker declare), dans l'ordre des documents -> (scores, provenance)."""
        m = self.modeles["rerank"]
        d = self._post("/rerank", {"model": m["id"], "query": requete, "documents": documents})
        sc = {int(x.get("index", 0)): float(x.get("relevance_score", 0.0)) for x in d.get("results", [])}
        return [sc.get(i, 0.0) for i in range(len(documents))], {"fournisseur": "service_llm", "modele": m["id"], "dimension": None}

    def chat(self, messages, modele=None, json_attendu=True, temperature=0.0, max_tokens=1500):
        """Reponse d'un LLM d'ServiceLlm -> (texte, provenance)."""
        mid = modele or self.modeles["llm"]["id"]
        corps = {"model": mid, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_attendu: corps["response_format"] = {"type": "json_object"}
        d = self._post("/chat/completions", corps)
        msg = d["choices"][0]["message"]
        return (msg.get("content") or ""), {"fournisseur": "service_llm", "modele": mid, "dimension": None}
