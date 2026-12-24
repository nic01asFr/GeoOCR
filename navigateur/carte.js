/* Page de lecture : le moteur GeoOCR tourne dans le worker, Atlas (composant publie, contrat BI) dessine la carte.
   La page garde l'etat (filtre, selection) ; Atlas l'affiche et rend les gestes de la personne. */
import { definir, installerStyles } from "./maison/composants.js";
import { Lecteur } from "./lecteur.js";
const ICI = new URL(".", import.meta.url), LANGUE = document.documentElement.lang === "en" ? "en" : "fr";
/* Textes : le francais est la cle, textes.en.json la traduction ; {0}, {1} : valeurs. */
const TEXTES = LANGUE === "en" ? (await (await fetch(new URL("textes.en.json", ICI))).json()).page : {};
const dit = (fr, ...v) => (TEXTES[fr] ?? fr).replace(/\{(\d)\}/g, (_, i) => v[i]);
installerStyles(); definir();

const ATLAS = new URL("https://nic01asfr.github.io/Widgets-Grist/atlas/");
const $ = (id) => document.getElementById(id);
const el = (nom, attrs = {}, ...enfants) => {
  const e = document.createElement(nom);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? "" : v);
  e.append(...enfants.filter((x) => x !== null && x !== undefined));
  return e;
};
const pluriel = (n, un, des) => `${n.toLocaleString(LANGUE)} ${dit(n > 1 ? des || un + "s" : un)}`;
const nu = (t) => String(t || "").normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

/* ---- Familles de lieux : couleur (palette de donnees du theme) et libelle ---- */
const GROUPES = {
  territoire: ["Communes et territoires", "--m-cat-7"], zone: ["Quartiers, lieux-dits et zones", "--m-cat-4"],
  voie: ["Rues, routes et transports", "--m-cat-5"], eau: ["Eau", "--m-cat-1"],
  bati: ["Ouvrages et bâtiments", "--m-cat-6"], nature: ["Espaces naturels", "--m-cat-3"], autre: ["Autres lieux", "--m-cat-2"],
};
const FAMILLES = { commune: "territoire", epci: "territoire", dept: "territoire", region: "territoire", zone: "zone", route: "voie", pr: "voie", voie_nommee: "voie",
  arret_tc: "voie", ligne_tc: "voie", aerodrome: "voie", hydro: "eau", masse_eau: "eau", ouvrage: "bati", bati: "bati", zonage: "nature" };
const ROLES = [["etudie", "Territoire étudié", "Territoire étudié"], ["site", "Lieux du projet", "Lieu du projet"], ["mention", "Autres lieux cités", "Lieu cité"]];
const role = (r) => (r === "territoire étudié" ? "etudie" : r === "site" ? "site" : "mention");
const couleur = (g) => getComputedStyle(document.documentElement).getPropertyValue(GROUPES[g][1]).trim();

/* ---- Etat ---- */
let lieux = [], secteurs = [], brut = null, titre = "", choisi = null, secteur = "", texte = "", groupeCible = null, vue = "document", suivre = true;
let lecteur = null;

/* ---- Lecture : worker ---- */
const ETAPES = [["moteur", "Préparer le moteur de lecture"], ["compiler", "Lire le texte et reconnaître les lieux"], ["exporter", "Tracer les lieux"], ["fin", "Afficher la carte"]];
let travail = null, moteur = null, attente = null, horloge = 0;
function demarrerMoteur() {
  if (moteur) return moteur;
  travail = new Worker(new URL("worker.js", ICI));
  travail.onmessage = ({ data: d }) => {
    if (d.type === "etape") return avancer(d.nom);
    const a = attente; attente = null;
    if (d.type === "erreur") a?.ko(new Error(d.message)); else a?.ok(d);
  };
  travail.onerror = (e) => { const a = attente; attente = null; a?.ko(new Error(e.message)); };
  moteur = (async () => demander({ type: "demarrer", cfg: await (await fetch(new URL("config.local.json", ICI), { cache: "no-store" })).json() }))();
  moteur.catch(() => { travail.terminate(); moteur = null; });
  return moteur;
}
const demander = (m) => new Promise((ok, ko) => { attente = { ok, ko }; travail.postMessage(m); });
function avancer(nom) {
  const i = ETAPES.findIndex((e) => e[0] === nom);
  if (i < 0) return;
  const ol = el("ol", {}, ...ETAPES.map((e, j) => el("li", { "data-etat": j < i ? "fait" : j === i ? "encours" : "avenir" }, dit(e[1]))));
  $("etapes").replaceChildren(el("m-etapes", {}, ol));
}
async function lireFichier(f) {
  $("message").replaceChildren(); $("depot").hidden = true; $("suivi").hidden = false; $("accueil").dataset.lit = "oui"; $("suivi-nom").textContent = f.name;
  const t0 = Date.now(); clearInterval(horloge);
  horloge = setInterval(() => { $("chrono").textContent = `${Math.round((Date.now() - t0) / 1000)} s`; }, 1000);
  avancer("moteur");
  try {
    await demarrerMoteur();
    const octets = await f.arrayBuffer(), nom = f.name.replace(/[^\p{L}\p{N}._-]+/gu, "_");
    const r = await demander({ type: "lire", nom, titre: f.name.replace(/\.[^.]+$/, ""), octets });
    avancer("fin");
    await montrer(r.resultat, f.name, octets);
  } catch (e) {
    console.error(e);
    accueil(/SANS_TEXTE/.test(e.message)
      ? [dit("Ce document ne contient pas de texte lisible"), dit("C'est sans doute un scan. Cette page ne reconnaît pas les caractères d'une image : il lui faut un PDF dont le texte se sélectionne.")]
      : [dit("La lecture n'a pas abouti"), dit("Le document n'a pas été modifié. Un nouvel essai ou un autre fichier peut suffire. Détail : {0}", e.message.trim().split("\n").pop().slice(0, 300))]);
  } finally { clearInterval(horloge); }
}
/* Le moteur attend ses lectures reseau par JSPI : sans elle, le dire avant tout depot. */
const COMPATIBLE = "Suspending" in WebAssembly;
function accueil(erreur) {
  $("resultat").hidden = true; $("outils").hidden = true; $("accueil").hidden = false; $("suivi").hidden = true; $("depot").hidden = false;
  $("titre").textContent = ""; $("titre").removeAttribute("role"); $("site").hidden = false; $("accueil").dataset.lit = "";
  $("message").replaceChildren(...(erreur ? [el("m-alerte", { ton: "erreur", titre: erreur[0] }, erreur[1])] : []));
}

/* ---- Resultat du moteur -> lieux de la page ---- */
const octets = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
const degzip = (b64) => new Response(new Blob([octets(b64)]).stream().pipeThrough(new DecompressionStream("gzip"))).text();
const fichier = (fin) => Object.keys(brut.fichiers).find((n) => n.endsWith(fin));
const lignes = async (n) => (brut.fichiers[n] ? (await degzip(brut.fichiers[n])).split("\n").filter(Boolean).map((l) => JSON.parse(l)) : []);
function etendue(g) {
  if (!g || !g.coordinates) return Infinity;      // France, Europe... : cites sans trace
  let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
  const v = (x) => { if (typeof x[0] === "number") { a = Math.min(a, x[0]); c = Math.max(c, x[0]); b = Math.min(b, x[1]); d = Math.max(d, x[1]); } else x.forEach(v); };
  v(g.coordinates); return (c - a) * (d - b);
}
async function montrer(resultat, nomFichier, contenu) {
  brut = resultat; titre = nomFichier; choisi = null; secteur = ""; texte = ""; groupeCible = null;
  const passages = new Map(), scenes = await lignes(fichier("_scenes.jsonl.gz"));
  const parFait = new Map();
  for (const a of await lignes(fichier("_edge_a.jsonl.gz"))) {
    parFait.set(a.geofact_id, a.feature_id);
    const l = passages.get(a.feature_id) || passages.set(a.feature_id, []).get(a.feature_id);
    if (!l.some((x) => x.texte === a.excerpt)) l.push({ page: a.page, texte: a.excerpt || "" });
  }
  let n = 0;
  lieux = resultat.scene.layers.flatMap((c) => c.geojson.features.map((f) => ({ forme: f.geometry && f.geometry.coordinates ? c.geometry_type : null, f })))
    .map((x) => ({ ...x, aire: etendue(x.f.geometry) })).sort((x, y) => (y.aire > x.aire) - (y.aire < x.aire))
    .map(({ forme, f }) => {
      const p = f.properties, ps = (passages.get(p.feature_id) || []).sort((a, b) => (a.page || 0) - (b.page || 0));
      return { id: ++n, cle: p.feature_id, forme, geometry: f.geometry, nom: p.nom, type: p.type, groupe: /:AERODROM/.test(p.identite) ? "voie" : FAMILLES[p.famille] || "autre", role: role(p.role),
        sur: p.statut !== "a_verifier" && p.statut !== "presomption_basse", identite: p.identite, approche: p.approche, relations: p.relations, passages: ps,
        index: nu([p.nom, p.type, ...ps.map((x) => x.texte)].join(" ")) };
    });
  for (const l of lieux) if (l.forme) mesurer(l);
  secteurs = scenes.filter((s) => s.scene.secteur).map((s) => ({ idx: String(s.idx), titre: s.scene.title, cles: new Set(s.scene.layers.flatMap((l) => l.feature_ids)) }));
  $("titre").textContent = nomFichier; $("titre").setAttribute("role", "heading"); $("titre").setAttribute("aria-level", "1"); $("site").hidden = true;
  document.title = dit("{0} : lieux lus par GeoOCR", nomFichier);
  $("accueil").hidden = true; $("resultat").hidden = false; $("outils").hidden = false;
  dessinerFiltres(); dessinerListe(); fermerFiche();
  const parCle = new Map(lieux.map((l) => [l.cle, l]));
  const mentions = (await lignes("geofacts.jsonl.gz")).map((g) => [g, parCle.get(parFait.get(g.id))]).filter((x) => x[1]).map(([g, l]) => (
    { page: g.ancrage.page || 1, cadre: g.ancrage.cadre, id: l.id, nom: l.nom, forme: g.mention.forme, citation: g.citation || "", couleur: `var(${GROUPES[l.groupe][1]})` }));
  lecteur.actif = null; changerVue("document");
  const ouverture = lecteur.ouvrir(contenu, nomFichier, mentions).then(() => {
    $("double").hidden = lecteur.total < 2; basculer("double", lecteur.double);
  }).catch((e) => { console.error(e); lecteur.fermer(); changerVue("lieux"); });
  await afficherCarte(); await ouverture; await appliquer(true);
}

/* ---- Volet : filtres, liste, fiche ---- */
const enPage = () => vue === "document" && suivre && lecteur.total > 0;
const surPage = () => { const v = new Set(lecteur.visibles()); return new Set([...v].flatMap((p) => (lecteur.mentions.get(p) || []).map((m) => m.id))); };
/* Lieux que la carte montre : ceux des pages affichees (le territoire etudie reste en repere), sinon ceux des filtres de la liste. */
function surCarte() {
  if (vue === "document") {
    if (!enPage()) return lieux;
    const s = surPage(); return lieux.filter((l) => s.has(l.id) || l.role === "etudie");
  }
  return retenus();
}
const retenus = () => {
  const s = secteurs.find((x) => x.idx === secteur), t = nu(texte).trim();
  return lieux.filter((l) => (!s || s.cles.has(l.cle)) && (!groupeCible || l.groupe === groupeCible) && (!t || l.index.includes(t)));
};
function dessinerFiltres() {
  const etudies = lieux.filter((l) => l.role === "etudie").map((l) => l.nom), doute = lieux.filter((l) => !l.sur).length;
  $("resume").textContent = lieux.length ? [etudies.length ? dit("Territoire étudié : {0}.", etudies.slice(0, 3).join(", ")) : "", `${pluriel(lieux.length, "lieu lu", "lieux lus")}.`, doute ? dit("À vérifier : {0}.", doute) : ""].filter(Boolean).join(" ") : "";
  const illisibles = brut.pages_sans_texte || [];
  $("illisibles").replaceChildren(...(illisibles.length ? [el("m-alerte", { ton: "attention", titre: dit("Pages à relire : {0} sur {1}", illisibles.length, brut.pages) },
    dit("Le texte y est absent ou illisible, des lieux peuvent manquer : p. {0}.", illisibles.slice(0, 12).join(", ") + (illisibles.length > 12 ? "…" : "")))] : []));
  $("zone-secteur").replaceChildren(...(secteurs.length > 1 ? [el("m-champ", { type: "select", libelle: dit("Secteur du document") },
    el("option", { value: "" }, dit("Tout le document")), ...secteurs.map((s) => el("option", { value: s.idx }, `${s.titre} (${s.cles.size})`)))] : []));
  const c = $("cherche").querySelector("input"); if (c) c.value = "";
}
function puce(l) {
  const s = el("span", { class: `puce ${l.forme === "line" ? "trait" : l.forme === "polygon" ? "aplat" : ""}`, "aria-hidden": "true" });
  s.style.setProperty("--c", `var(${GROUPES[l.groupe][1]})`); return s;
}
/* Legende et filtre en un : la couleur de chaque famille, son nom, son compte. */
function dessinerFamilles() {
  const G = Object.keys(GROUPES).map((g) => [g, lieux.filter((l) => l.groupe === g).length]).filter((x) => x[1]);
  $("familles").replaceChildren(...G.map(([g, n]) => {
    const p = el("span", { class: "puce", "aria-hidden": "true" }); p.style.setProperty("--c", `var(${GROUPES[g][1]})`);
    return el("button", { type: "button", "data-groupe": g, "aria-pressed": String(groupeCible === g) }, p, el("span", {}, dit(GROUPES[g][0])), el("span", { class: "nb" }, String(n)));
  }));
}
function dessinerListe() {
  const R = retenus(), filtre = R.length !== lieux.length || groupeCible;
  dessinerFamilles();
  $("compte").textContent = filtre ? dit("{0} sur {1}", R.length, pluriel(lieux.length, "lieu", "lieux")) : pluriel(lieux.length, "lieu", "lieux");
  $("effacer").hidden = !filtre;
  const blocs = ROLES.map(([r, pluriels]) => {
    const L = R.filter((l) => l.role === r).sort((a, b) => b.passages.length - a.passages.length || a.nom.localeCompare(b.nom, "fr"));
    if (!L.length) return null;
    return el("section", {}, el("h2", {}, dit(pluriels), el("span", {}, String(L.length))), el("ul", {}, ...L.map((l) => {
      const pages = [...new Set(l.passages.map((p) => p.page).filter(Boolean))];
      return el("li", {}, el("button", { type: "button", class: "lieu", "data-id": l.id, "aria-current": l.id === choisi ? "true" : null }, puce(l), el("b", {}, l.nom),
        el("span", { class: "nb" }, l.passages.length > 1 ? pluriel(l.passages.length, "passage") : ""),
        el("small", {}, [l.type, pages.length ? `p. ${pages.slice(0, 4).join(", ")}${pages.length > 4 ? "…" : ""}` : "", l.sur ? "" : dit("à vérifier"), l.forme ? "" : dit("non tracé")].filter(Boolean).join(" · "))));
    })));
  }).filter(Boolean);
  $("liste").replaceChildren(...(blocs.length ? blocs : [lieux.length
    ? el("m-vide", { titre: dit("Aucun lieu ne correspond") }, dit("Un autre secteur, un autre mot ou « Tout afficher » en montrera davantage."))
    : el("m-vide", { titre: dit("Aucun lieu reconnu") }, dit("Ce document ne cite pas de lieu que les référentiels permettent de situer."))]));
}
function surligner(t, nom) {
  const i = nu(t).length === t.length ? nu(t).indexOf(nu(nom)) : -1;
  return i < 0 ? [t] : [t.slice(0, i), el("mark", {}, t.slice(i, i + nom.length)), t.slice(i + nom.length)];
}
let defilement = 0;
function ouvrirFiche(l, focus) {
  if (!$("vue-liste").hidden) defilement = $("volet").scrollTop;
  const retour = el("m-bouton", { variante: "discret", taille: "petit" }, dit("Retour à la liste"));
  retour.addEventListener("click", () => choisir(null, true));
  $("vue-fiche").replaceChildren(...[el("div", {}, retour), el("h2", { tabindex: "-1" }, l.nom),
    ...(l.sur ? [] : [el("m-alerte", { ton: "attention", titre: dit("Emplacement à vérifier") }, dit("Le texte ne suffit pas à trancher : ce lieu peut être un homonyme."))]),
    el("dl", {}, el("dt", {}, dit("Type")), el("dd", {}, l.type), el("dt", {}, dit("Rôle")), el("dd", {}, dit(ROLES.find((r) => r[0] === l.role)[2])),
      ...(l.identite ? [el("dt", {}, dit("Référence")), el("dd", {}, l.identite)] : [])),
    ...[l.approche, l.relations].filter(Boolean).map((t) => el("p", {}, t)),
    l.forme ? null : el("p", { class: "note" }, dit("Ce lieu est trop vaste pour être tracé sur la carte.")),
    el("h3", {}, pluriel(l.passages.length, "passage")),
    el("ol", {}, ...l.passages.map((p) => el("li", {}, p.page && lecteur.total ? el("button", { type: "button", class: "vers-page", "data-page": p.page }, dit("Page {0} : voir dans le document", p.page)) : el("p", {}, p.page ? dit("Page {0}", p.page) : dit("Sans page")), el("p", {}, ...surligner(p.texte, l.nom)))))].filter(Boolean));
  $("vue-liste").hidden = true; $("vue-fiche").hidden = false; $("volet").scrollTop = 0;
  if (focus) $("vue-fiche").querySelector("h2").focus();
}
function fermerFiche() { $("vue-fiche").hidden = true; $("vue-liste").hidden = false; $("volet").scrollTop = defilement; }
async function choisir(id, versCarte) {
  const avant = choisi; choisi = id;
  const l = lieux.find((x) => x.id === id);
  if (vue === "document") {
    // le document reste sous les yeux : la bulle de la carte porte la fiche ; un lieu d'une autre page y conduit
    lecteur.marquer(id);
    for (const b of $("etiquettes").querySelectorAll("[data-lieu]")) b.setAttribute("aria-pressed", String(Number(b.dataset.lieu) === id));
    if (l && !versCarte && !surPage().has(id)) { const p = l.passages.find((x) => x.page); if (p) await lecteur.aller(p.page); }
    if (versCarte && client && (!l || l.forme)) {
      await essayer(client.select(id));
      if (l && petits([l]).length) await essayer(client.fitTo([id]));      // reduit a un repere : la carte s'en approche
    }
    dessinerListe(); return;
  }
  if (l) ouvrirFiche(l, versCarte); else fermerFiche();
  dessinerListe();
  if (!l && versCarte && avant) $("liste").querySelector(`[data-id="${avant}"]`)?.focus();
  if (versCarte && client && (!l || l.forme)) { await essayer(client.select(id));
    if (l) await essayer(l.forme === "point" ? client.flyTo({ center: centre(l), zoom: 13.5 }) : client.fitTo([id])); }
}

const centre = (l) => (l.geometry.type === "Point" ? l.geometry.coordinates : l.geometry.coordinates[0]);

/* ---- Document : pages, survol, choix ---- */
const basculer = (id, v) => { $(id).toggleAttribute("active", v); $(id).querySelector("[role=switch]")?.setAttribute("aria-checked", String(v)); };
function changerVue(v) {
  vue = v; $("vue").valeur = v; $("resultat").dataset.vue = v;
  for (const i of ["vue-document", "tourner"]) $(i).hidden = v !== "document";
  $("double").hidden = v !== "document" || lecteur.total < 2; $("vue-liste").hidden = v !== "lieux"; $("vue-fiche").hidden = true;
}
function direPages() {
  const v = lecteur.visibles(), ids = surPage(), n = ids.size;
  $("suivre").hidden = lecteur.total < 2; $("aller").value = v[0]; $("aller").max = lecteur.total; $("total").textContent = dit("sur {0}", lecteur.total);
  $("pages").textContent = n ? dit(v.length > 1 ? "Sur ces deux pages : {0}" : "Sur cette page : {0}", pluriel(n, "lieu", "lieux")) : dit(v.length > 1 ? "Aucun lieu sur ces deux pages" : "Aucun lieu sur cette page");
  for (const [id, fin] of [["precedente", v[0] === 1], ["suivante", v[v.length - 1] === lecteur.total]]) $(id).toggleAttribute("desactive", fin);
  // legende des couleurs et liste des lieux de la page en un : chaque famille, puis ses lieux
  $("etiquettes").replaceChildren(...Object.keys(GROUPES).map((g) => {
    const L = lieux.filter((l) => ids.has(l.id) && l.groupe === g).sort((a, b) => a.nom.localeCompare(b.nom, "fr"));
    if (!L.length) return null;
    const p = el("span", { class: "puce", "aria-hidden": "true" }); p.style.setProperty("--c", `var(${GROUPES[g][1]})`);
    return el("div", { class: "famille" }, el("h3", {}, p, dit(GROUPES[g][0])), el("ul", {}, ...L.map((l) => el("li", {}, el("button", { type: "button", "data-lieu": l.id, "aria-pressed": String(l.id === choisi) }, l.nom, l.sur ? null : el("span", { class: "doute" }, dit("à vérifier")))))));
  }).filter(Boolean));
}
lecteur = new Lecteur($("feuilles"));
let pagesVues = 0;
lecteur.addEventListener("pages", () => { direPages(); clearTimeout(pagesVues); pagesVues = setTimeout(() => appliquer(suivre), 120); });
let survol = 0;
const survoler = (id) => {
  clearTimeout(survol); survol = setTimeout(() => { if (client) essayer(client.highlight(id ? [id, id + REPERE] : [])); }, id ? 40 : 120);
};
lecteur.addEventListener("survol", ({ detail: { id } }) => survoler(id));
for (const [entre, sort] of [["pointerover", "pointerout"], ["focusin", "focusout"]]) {
  $("etiquettes").addEventListener(entre, (e) => { const b = e.target.closest("[data-lieu]"); if (b) { survoler(Number(b.dataset.lieu)); lecteur.marquer(Number(b.dataset.lieu)); } });
  $("etiquettes").addEventListener(sort, (e) => { if (e.target.closest("[data-lieu]")) { survoler(null); lecteur.marquer(choisi); } });
}
$("etiquettes").addEventListener("click", (e) => { const b = e.target.closest("[data-lieu]"); if (b) choisir(Number(b.dataset.lieu), true); });
$("aller").addEventListener("change", (e) => { const n = Math.round(Number(e.target.value)); if (n >= 1) lecteur.aller(n); else direPages(); });
$("aller").addEventListener("focus", (e) => e.target.select());

/* Partage de la largeur : a la souris, au doigt ou aux fleches ; un double clic revient au depart. */
const partager = (x) => { const p = Math.round(Math.max(30, Math.min(75, x))); $("resultat").style.setProperty("--part", `${p}%`); $("separateur").setAttribute("aria-valuenow", p); };
$("separateur").addEventListener("pointerdown", (e) => { e.preventDefault(); $("separateur").setPointerCapture(e.pointerId); });
$("separateur").addEventListener("pointermove", (e) => { if ($("separateur").hasPointerCapture(e.pointerId)) { const r = $("resultat").getBoundingClientRect(); partager(100 * (e.clientX - r.left) / r.width); } });
$("separateur").addEventListener("dblclick", () => partager(54));
$("separateur").addEventListener("keydown", (e) => { const d = { ArrowLeft: -4, ArrowRight: 4 }[e.key]; if (d) { e.preventDefault(); partager(Number($("separateur").getAttribute("aria-valuenow")) + d); } });
lecteur.addEventListener("choix", ({ detail: { id } }) => choisir(id, true));
$("precedente").addEventListener("click", () => lecteur.precedent());
$("suivante").addEventListener("click", () => lecteur.suivant());
$("double").addEventListener("change", (e) => lecteur.regler(e.detail.active));
$("suivre").addEventListener("change", (e) => { suivre = e.detail.active; appliquer(true); });
$("vue").addEventListener("change", (e) => { if (!e.detail) return; changerVue(e.detail.valeur); if (e.detail.valeur === "document") lecteur.dessiner(); appliquer(true); });
$("feuilles").addEventListener("keydown", (e) => {
  const sens = { ArrowRight: "suivant", PageDown: "suivant", ArrowLeft: "precedent", PageUp: "precedent" }[e.key];
  if (sens) { e.preventDefault(); lecteur[sens](); }
});
$("vue-fiche").addEventListener("click", (e) => {
  const b = e.target.closest("[data-page]"); if (!b) return;
  const id = choisi; changerVue("document"); lecteur.aller(Number(b.dataset.page)).then(() => lecteur.marquer(id));
});

/* ---- Carte : Atlas ---- */
let client = null, connexion = null;
const essayer = (p) => p.catch((e) => { console.warn("Atlas :", e.code || "", e.message); return null; });
const sombre = () => document.documentElement.dataset.mode ? document.documentElement.dataset.mode === "sombre" : matchMedia("(prefers-color-scheme: dark)").matches;
const COUCHES = [
  ["territoires", "Territoires cités", "polygon", (l) => l.forme === "polygon" && l.groupe === "territoire" && l.role !== "etudie"],
  ["etudies", "Territoire étudié", "polygon", (l) => l.forme === "polygon" && l.groupe === "territoire" && l.role === "etudie"],
  ["zones", "Zones et bâtiments", "polygon", (l) => l.forme === "polygon" && l.groupe !== "territoire"],
  ["lignes", "Rues, routes et cours d'eau", "line", (l) => l.forme === "line"],
  ["points", "Lieux ponctuels", "point", (l) => l.forme === "point"],
  ["reperes", "Repères des petits objets", "point", (l) => aReperer(l)],
];
const couchesPresentes = () => COUCHES.filter((c) => lieux.some(c[3]));
/* Un objet trace plus petit que PETIT pixels au zoom courant ne se voit plus : un repere le montre, et s'efface des que la forme se lit. */
const PETIT = 18, PETIT_TERRITOIRE = 12, REPERE = 1e6;
let zoomCarte = 6, reperes = "";
function mesurer(l) {
  let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
  const pts = [], v = (x) => { if (typeof x[0] === "number") { pts.push(x); a = Math.min(a, x[0]); c = Math.max(c, x[0]); b = Math.min(b, x[1]); d = Math.max(d, x[1]); } else x.forEach(v); };
  // une commune et ses iles lointaines : la partie principale seule dit si la forme se lit
  const G = l.geometry; v(G.type === "MultiPolygon" ? G.coordinates.reduce((x, y) => (y[0].length > x[0].length ? y : x)) : G.coordinates);
  const m = [(a + c) / 2, (b + d) / 2], k = Math.cos(m[1] * Math.PI / 180), loin = (p) => ((p[0] - m[0]) * k) ** 2 + (p[1] - m[1]) ** 2;
  // sur le trace ou le contour, pas au milieu d'une courbe ; une surface compacte prend son milieu
  l.repere = l.forme === "polygon" ? m : pts.reduce((x, y) => (loin(y) < loin(x) ? y : x));
  l.taille = Math.max(c - a, (d - b) / k);
}
const aReperer = (l) => (l.forme === "line" || l.forme === "polygon") && l.taille < 0.3;
const petits = (L) => L.filter((l) => aReperer(l) && l.taille * 512 * 2 ** zoomCarte / 360 < (l.groupe === "territoire" ? PETIT_TERRITOIRE : PETIT)).map((l) => l.cle);
async function reperer(force) {
  if (!client || !lieux.some(aReperer)) return;
  const v = petits(surCarte()), k = v.join();
  if (!force && k === reperes) return;
  reperes = k; await essayer(client.setFilter("garde-reperes", v));
}
function scene() {
  const donnees = {}, encre = getComputedStyle(document.documentElement).getPropertyValue("--kit-texte-2").trim(), accent = getComputedStyle(document.documentElement).getPropertyValue("--kit-accent").trim();
  const layers = couchesPresentes().map(([id, name, geometry_type, garde], order) => {
    const L = lieux.filter(garde);
    donnees[id] = L.map((l) => ({ type: "Feature", id: id === "reperes" ? l.id + REPERE : l.id, geometry: id === "reperes" ? { type: "Point", coordinates: l.repere } : l.geometry, properties: { cle: l.cle, nom: l.nom, type: l.type, groupe: l.groupe,
      role: dit(ROLES.find((r) => r[0] === l.role)[2]) + (l.sur ? "" : ` (${dit("à vérifier")})`), pages: [...new Set(l.passages.map((p) => p.page).filter(Boolean))].slice(0, 6).join(", ") } }));
    const G = Object.keys(GROUPES).filter((g) => L.some((l) => l.groupe === g));
    const declarative = id === "etudies" ? { kind: "single", color: accent, opacity: 0.08 }
      : id === "territoires" ? { kind: "single", color: couleur("territoire"), opacity: 0.14 }
        : { kind: "categorized", field: "groupe", opacity: 0.45, stops: G.map((g) => ({ value: g, label: dit(GROUPES[g][0]), color: couleur(g), opacity: geometry_type === "polygon" ? 0.45 : 1 })) };
    const visuel = id === "etudies" ? { contour: { couleur: accent, largeur: 2 } } : id === "territoires" ? { contour: { couleur: encre, largeur: 1 } }
      : geometry_type === "polygon" ? { contour: { couleur: encre, largeur: 1 } } : geometry_type === "line" ? { largeur: 4 } : { type: "cercles", rayon: id === "reperes" ? 6 : 7 };
    return { id, name: dit(name), order, geometry_type, visible: true, cle: "cle", style: { declarative }, visuel,
      controls: [{ id: `garde-${id}`, field: "cle", type: "select" }],
      bulle: { titre: "{nom}", champs: [{ champ: "type", libelle: dit("Type") }, { champ: "role", libelle: dit("Rôle") }, { champ: "pages", libelle: dit("Pages") }], actions: [{ id: "passages", libelle: dit("Tous ses passages") }] } };
  });
  return [{ version: "0.2.2", title: titre, layers }, donnees];
}
async function connecter() {
  const { creerClient, transportFenetre } = await import(new URL("lib/bi/client.js", ATLAS).href);
  const u = new URL(ATLAS);
  for (const [k, v] of [["bi", "1"], ["navbar", "false"], ["mode", "view"], ["hote", location.origin]]) u.searchParams.append(k, v);
  const c = creerClient({ delai: 30000, delaiConnexion: 60000, transport: transportFenetre({ fenetre: window, cadre: $("cadre"), origineComposant: u.origin }) });
  const lieu = (id) => (id == null ? null : Number(id) % REPERE);
  c.on("select", (e) => choisir(lieu(e.featureId), false));
  c.on("hover", (e) => lecteur.marquer(lieu(e.featureId) ?? choisi));
  c.on("action", (e) => { if (e.actionId === "passages") { changerVue("lieux"); choisir(lieu(e.featureId), false); } });
  c.on("camera", (e) => { if (Number.isFinite(e.zoom)) { zoomCarte = e.zoom; reperer(); } }, { origine: "tout" });      // aussi les cadrages demandes par la page
  $("cadre").src = u.href;
  await c.connecter();
  client = c;
}
async function habiller() {
  const { charteHerite } = await import(new URL("lib/bi/herite.js", ATLAS).href);
  await essayer(client.appeler("setTheme", charteHerite($("volet")).charte || charteHerite($("volet")), { remplacer: true }));
  await essayer(client.setFond(sombre() ? "plan" : "atlas"));
}
async function poser() {
  const [manifeste, donnees] = scene();
  const r = await client.setScene(manifeste, donnees);
  if (r && r._avertissements && Object.keys(r._avertissements).length) console.warn("Atlas, avertissements :", JSON.stringify(r._avertissements));
  await cadrer();
}
/* Cadre utile : les lieux surs du secteur, sans les territoires englobants ni les homonymes possibles. */
async function cadrer() {
  const page = enPage() ? surPage() : null;
  if (page) {
    // la page commande le cadre : ses lieux surs, sans les grands territoires s'il y a plus precis
    const P = lieux.filter((l) => page.has(l.id) && l.forme), S = P.filter((l) => l.sur), fins = S.filter((l) => l.groupe !== "territoire");
    // une liste de communes se cadre sur ses communes, pas sur le seul lieu plus precis de la page
    const c = fins.length * 3 >= S.filter((l) => l.type === "Commune").length && fins.length ? fins : S.length ? S : P;
    if (c.length) {
      if (c.length === 1 && c[0].forme === "point") await essayer(client.flyTo({ center: centre(c[0]), zoom: 13.5 }));
      else await essayer(client.fitTo(c.map((l) => l.id)));
      return;
    }
  }
  const R = (page ? lieux : surCarte()).filter((l) => l.forme), projet = R.filter((l) => l.sur && l.role !== "mention"), surs = R.filter((l) => l.sur);
  const etudies = projet.filter((l) => l.role === "etudie");
  const c = etudies.length ? etudies : projet.length ? projet : surs.length ? surs : R;
  if (c.length) await essayer(client.fitTo(c.map((l) => l.id)));
}
async function afficherCarte() {
  $("carte-message").replaceChildren();
  try {
    connexion ||= connecter(); await connexion;
    await habiller(); await poser();
  } catch (e) {
    connexion = null; console.error(e);
    const b = el("m-bouton", { variante: "secondaire", taille: "petit" }, dit("Réessayer")); b.addEventListener("click", afficherCarte);
    $("carte-message").replaceChildren(el("m-alerte", { ton: "erreur", titre: dit("La carte ne s'est pas affichée") }, dit("La liste des lieux et les passages restent consultables."), " ", b));
  }
}
async function appliquer(recadrer) {
  dessinerListe();
  if (!client) return;
  const R = surCarte(), tout = R.length === lieux.length;
  // une bulle ouverte sur un lieu que la page ne montre plus se ferme
  if (vue === "document" && choisi && !R.some((l) => l.id === choisi)) { choisi = null; lecteur.marquer(null); await essayer(client.select(null)); }
  await reperer(true);
  await Promise.all(couchesPresentes().filter((c) => c[0] !== "reperes").map(([id, , , garde]) => essayer(client.setFilter(`garde-${id}`, tout ? null : R.filter(garde).map((l) => l.cle)))));
  if (recadrer) await cadrer();
}

/* ---- Exports ---- */
async function exporter(quoi) {
  const base = titre.replace(/\.[^.]+$/, "");
  const [nom, contenu, type] = quoi === "lieux" ? [`${base}-lieux.geojson`, await degzip(brut.fichiers["lieux.geojson.gz"]), "application/geo+json"]
    : quoi === "faits" ? [`${base}-faits.jsonl`, await degzip(brut.fichiers["geofacts.jsonl.gz"]), "application/x-ndjson"]
      : [`${base}-scene.json`, JSON.stringify(brut.scene), "application/json"];
  const a = el("a", { download: nom, href: URL.createObjectURL(new Blob([contenu], { type })) }); a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

/* ---- Gestes ---- */
$("choisir").addEventListener("click", () => $("fichier").click());
$("fichier").addEventListener("change", (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) lireFichier(f); });
$("exemple").addEventListener("click", async () => lireFichier(new File([await (await fetch(new URL("exemple.txt", ICI))).blob()], dit("Exemple.txt"))));
$("autre").addEventListener("click", () => accueil());
$("exporter").addEventListener("choix", (e) => exporter(e.detail.valeur));
for (const t of ["dragover", "dragleave", "drop"]) addEventListener(t, (e) => {
  e.preventDefault(); $("depot").classList.toggle("survol", t === "dragover");
  if (t === "drop" && COMPATIBLE && $("suivi").hidden && e.dataTransfer.files[0]) lireFichier(e.dataTransfer.files[0]);
});
$("liste").addEventListener("click", (e) => { const b = e.target.closest(".lieu"); if (b) choisir(Number(b.dataset.id), true); });
$("familles").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  groupeCible = groupeCible === b.dataset.groupe ? null : b.dataset.groupe; appliquer();
  $("familles").querySelector(`[data-groupe="${b.dataset.groupe}"]`).focus();
});
let delai = 0;
$("cherche").addEventListener("input", (e) => { texte = e.target.value; clearTimeout(delai); delai = setTimeout(appliquer, 200); });
$("zone-secteur").addEventListener("change", (e) => { secteur = e.target.value; appliquer(true); });
$("effacer").addEventListener("click", () => {
  texte = ""; secteur = ""; groupeCible = null; dessinerFiltres(); appliquer(true);
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (client && !$("resultat").hidden) habiller().then(poser); });

/* ---- Mise au point : ?relire=<nom> reprend un resultat deja enregistre dans resultats/ ---- */
const relire = new URLSearchParams(location.search).get("relire");
if (relire && ["127.0.0.1", "localhost"].includes(location.hostname)) montrer((await (await fetch(`resultats/${relire}.json`)).json()).resultat, relire, await (await fetch(`docs/${relire}`)).arrayBuffer());
else if (COMPATIBLE) demarrerMoteur().catch(() => {});
else { accueil([dit("Ce navigateur ne peut pas lire de document ici"), dit("Cette page demande une version récente de Chrome ou d'Edge, sur ordinateur.")]); for (const i of ["choisir", "exemple"]) $(i).setAttribute("desactive", ""); }
window.__page = { lieux: () => lieux, client: () => client, lecteur, choisir };
