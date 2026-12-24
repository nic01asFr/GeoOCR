/* Worker de l'essai : Pyodide, registre monte a la demande, lectures partielles de l'index. */
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/";
importScripts(PYODIDE + "pyodide.js");
let DEPOT = "https://huggingface.co/datasets/nicO1asFr/GeoOCR/resolve/main/";
const REG = "/registre";
const compte = { registre: { requetes: 0, octets: 0, fichiers: [] }, index: { requetes: 0, octets: 0 } };
let URL_INDEX = null, adresse = null, py = null;      // adresse : celle ou l'hebergeur redirige, gardee pour les lectures suivantes
const dire = (type, d) => postMessage({ type, ...d });
self.etape = (nom) => dire("etape", { nom });

/* Plages du fichier d'index, voisines groupees, 6 requetes a la fois. */
self.lirePlages = async (plages) => {
  const P = plages.map((p, i) => ({ a: p[0], n: p[1], i })).sort((x, y) => x.a - y.a);
  const groupes = [];
  for (const p of P) {
    const g = groupes[groupes.length - 1];
    if (g && p.a - g.b <= 65536 && p.a + p.n - g.a < 8e6) { g.b = Math.max(g.b, p.a + p.n); g.p.push(p); }
    else groupes.push({ a: p.a, b: p.a + p.n, p: [p] });
  }
  const sortie = new Array(plages.length);
  let k = 0;
  const fil = async () => {
    while (k < groupes.length) {
      const g = groupes[k++];
      let u = null;
      for (let essai = 0; u === null; essai++) {
        try {
          // no-store : sinon le cache de Chrome fait attendre chaque lecture partielle de la meme adresse
          const r = await fetch(adresse || URL_INDEX, { cache: "no-store", headers: { Range: `bytes=${g.a}-${g.b - 1}` } });
          if (r.status !== 206) throw new Error("HTTP " + r.status);
          adresse = r.url;
          u = new Uint8Array(await r.arrayBuffer());
        } catch (e) { adresse = null; if (essai >= 3) throw e; await new Promise((s) => setTimeout(s, 300 * 2 ** essai)); }
      }
      compte.index.requetes++; compte.index.octets += u.length;
      for (const p of g.p) sortie[p.i] = u.slice(p.a - g.a, p.a - g.a + p.n);
    }
  };
  await Promise.all(Array.from({ length: 6 }, fil));
  return sortie;
};

/* Reponses JSON d'un service, en texte, 6 requetes a la fois ; null pour celle qui n'aboutit pas. */
self.lireReponses = async (adresses) => {
  const sortie = new Array(adresses.length).fill(null);
  let k = 0;
  await Promise.all(Array.from({ length: 6 }, async () => {
    while (k < adresses.length) {
      const i = k++;
      for (let essai = 0; essai < 2 && sortie[i] === null; essai++) {
        try { const r = await fetch(adresses[i], { signal: AbortSignal.timeout(20000) }); if (r.ok) sortie[i] = await r.text(); } catch (e) { /* second essai, puis null */ }
      }
    }
  }));
  return sortie;
};

/* Fichiers du registre que toute lecture demande : pris d'avance, en parallele, pendant que Python demarre. */
const avance = new Map();
const COMMUNS = /^index\/(c\.(communes_france|territoires_fr|grammaire_noms|lecture\.mots_courants|classes\.formes|grammaire_interrogee|cles_de_lecture|predicats_textuels|anti_lexique_prenoms|territoire_documents\.noms_courants)|dinum\.geoapi\.(departements|regions))\.parquet$|^index\/.*\.manifeste\.json$|^sources\/profil_|^cache\/zonages\/catalogue\/|^cache\/transport\/(jeux|epci_des_communes)\.json$/;
async function prendreAvance(liste) {
  let k = 0;
  await Promise.all(Array.from({ length: 6 }, async () => {
    while (k < liste.length) { const u = liste[k++]; const x = await fetch(u); if (x.ok) avance.set(u, new Uint8Array(await x.arrayBuffer())); }
  }));
}

/* Fichier du registre telecharge a sa premiere lecture (requete synchrone, permise dans un worker). */
function monter(FS, chemin, url, taille) {
  const i = chemin.lastIndexOf("/");
  FS.mkdirTree(chemin.slice(0, i));
  const noeud = FS.createFile(chemin.slice(0, i), chemin.slice(i + 1), {}, true, true);
  let lu = false;
  const charger = () => {
    if (lu) return;
    if (taille > 6e7) throw new Error("fichier trop gros demande au registre : " + chemin);
    if (avance.has(url)) {
      noeud.contents = avance.get(url); avance.delete(url); lu = true;
      compte.registre.requetes++; compte.registre.octets += taille; compte.registre.fichiers.push([chemin.slice(REG.length + 1), taille]);
      return;
    }
    const x = new XMLHttpRequest();
    x.open("GET", url, false); x.responseType = "arraybuffer"; x.send();
    if (x.status !== 200) throw new Error("HTTP " + x.status + " " + url);
    noeud.contents = new Uint8Array(x.response); lu = true;
    compte.registre.requetes++; compte.registre.octets += taille; compte.registre.fichiers.push([chemin.slice(REG.length + 1), taille]);
  };
  let forcee = null;
  Object.defineProperty(noeud, "usedBytes", { get: () => (forcee === null ? taille : forcee), set: (v) => { forcee = v; if (v === 0) lu = true; }, configurable: true });
  const ops = noeud.stream_ops, neuf = {};
  for (const k of Object.keys(ops)) neuf[k] = k === "llseek" ? ops[k] : (...a) => { charger(); return ops[k](...a); };
  noeud.stream_ops = neuf;
}

async function demarrer(cfg) {
  const t0 = performance.now(), T = {};
  URL_INDEX = cfg.index;
  if (cfg.depot) DEPOT = cfg.depot;
  const manifestes = (async () => {
    const index = await (await fetch(DEPOT + "index.json")).json();
    const M = await Promise.all(Object.entries(index.paquets).map(async ([nom, vs]) => {
      const v = vs[vs.length - 1], brut = await (await fetch(`${DEPOT}${nom}/${v}/paquet.json`)).text();
      return { nom, v, octets: brut.length, m: JSON.parse(brut) };
    }));
    const pris = prendreAvance(M.flatMap(({ nom, v, m }) => m.fichiers.filter((f) => COMMUNS.test(f.chemin)).map((f) => `${DEPOT}${nom}/${v}/fichiers/${f.chemin}`)));
    return { M, pris };
  })();
  py = await loadPyodide({ indexURL: PYODIDE, env: { GEOOCR_REGISTRE: REG, HOME: "/home/pyodide" } });
  await py.loadPackage(["duckdb", "pandas", "geopandas", "pyarrow", "pyproj", "shapely", "scipy", "h3", "jsonschema", "requests", "pyodide-http",
                        "micropip", "pillow", "cryptography", "charset-normalizer"], { messageCallback: () => {} });
  T.python_s = (performance.now() - t0) / 1000;
  await py.runPythonAsync("import micropip\nawait micropip.install(['pypdf==7.4.2','pdfminer.six==20260107'], deps=False)");
  py.FS.mkdirTree("/app");
  for (const f of ["navigateur.py", "ahocorasick.py"]) py.FS.writeFile("/app/" + f, await (await fetch(f, { cache: "no-store" })).text());
  py.unpackArchive(await (await fetch("geoocr.zip", { cache: "no-store" })).arrayBuffer(), "zip", { extractDir: "/app" });
  T.paquets_s = (performance.now() - t0) / 1000;
  const installes = {}, { M, pris } = await manifestes;
  let octets = 0;
  for (const { nom, v, octets: n, m } of M) {
    octets += n;
    for (const f of m.fichiers) monter(py.FS, `${REG}/${f.chemin}`, `${DEPOT}${nom}/${v}/fichiers/${f.chemin}`, f.octets);
    installes[nom] = { version: v, ensembles: Array.isArray(m.ensembles) ? m.ensembles : Object.keys(m.ensembles), depot: DEPOT };
  }
  await pris;
  compte.manifestes = octets;
  py.FS.mkdirTree("/lectures");
  T.registre_s = (performance.now() - t0) / 1000;
  await py.runPythonAsync("import sys; sys.path.insert(0, '/app')\nimport navigateur");
  py.globals.set("_a", JSON.stringify(cfg.positions)); py.globals.set("_b", JSON.stringify(installes));
  await py.runPythonAsync("navigateur.demarrer(_a, _b)");
  T.pret_s = (performance.now() - t0) / 1000;
  dire("pret", { temps: T, compte });
}

onmessage = async (e) => {
  try {
    if (e.data.type === "demarrer") await demarrer(e.data.cfg);
    if (e.data.type === "lire") {
      const avant = JSON.parse(JSON.stringify(compte));
      py.FS.writeFile("/" + e.data.nom, new Uint8Array(e.data.octets));
      py.globals.set("_f", "/" + e.data.nom); py.globals.set("_t", e.data.titre || null);
      const r = await py.runPythonAsync("navigateur.lire(_f, _t)");
      dire("lu", { resultat: JSON.parse(r), compte, avant, memoire: py._module.HEAPU8.length });
    }
  } catch (err) { dire("erreur", { message: String(err && err.message || err).slice(-6000), compte }); }
};
