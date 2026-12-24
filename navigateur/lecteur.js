/* Lecteur du document : pages dessinees dans le navigateur (pdf.js) ou texte simple, une ou deux a la fois ; chaque lieu cite
   est un bouton pose sur son mot (cadre du mot donne par le moteur : points, origine en haut a gauche de la page). */
const PDFJS = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38/build/";
let lib = null;
const pdfjs = () => (lib ||= import(PDFJS + "pdf.min.mjs").then((m) => { m.GlobalWorkerOptions.workerSrc = PDFJS + "pdf.worker.min.mjs"; return m; }));
const espace = (t) => String(t).replace(/’/g, "'").replace(/\s+/g, " ");

export class Lecteur extends EventTarget {
  /* zone : element qui recoit les pages. Evenements : pages {pages}, survol {id|null}, choix {id}. */
  constructor(zone) {
    super(); this.zone = zone; this.fermer();
    let l = 0, attente = 0;
    new ResizeObserver(([e]) => {
      const n = Math.round(e.contentRect.width);
      if (!this.total || !n || Math.abs(n - l) < 8) return;
      l = n; clearTimeout(attente); attente = setTimeout(() => this.dessiner(), 150);
    }).observe(zone);
    const cible = (e) => e.target.closest?.("[data-lieu]");
    const dire = (nom, id) => this.dispatchEvent(new CustomEvent(nom, { detail: { id } }));
    for (const t of ["pointerover", "focusin"]) zone.addEventListener(t, (e) => { const b = cible(e); if (b) dire("survol", Number(b.dataset.lieu)); });
    for (const t of ["pointerout", "focusout"]) zone.addEventListener(t, (e) => { if (cible(e)) dire("survol", null); });
    zone.addEventListener("click", (e) => { const b = cible(e); if (b) dire("choix", Number(b.dataset.lieu)); });
  }
  fermer() {
    this.doc?.destroy?.(); this.doc = null; this.textes = null; this.total = 0; this.page = 1; this.double = false; this.couverture = true;
    this.mentions = new Map(); this.tour = 0; this.zone.replaceChildren();
  }
  /* mentions : [{page, cadre, id, nom, forme, citation}] */
  async ouvrir(octets, nom, mentions) {
    this.fermer();
    for (const m of mentions) (this.mentions.get(m.page) || this.mentions.set(m.page, []).get(m.page)).push(m);
    if (/\.pdf$/i.test(nom)) {
      const L = await pdfjs();
      this.doc = await L.getDocument({ data: new Uint8Array(octets.slice(0)), isEvalSupported: false, disableFontFace: true,
        cMapUrl: PDFJS + "../cmaps/", cMapPacked: true, standardFontDataUrl: PDFJS + "../standard_fonts/" }).promise;
      this.total = this.doc.numPages;
      const d = await this.doc.getPageLayout().catch(() => "");
      this.double = /^Two/.test(d) && this.total > 1; this.couverture = !/Left$/.test(d);
    } else {
      this.textes = new TextDecoder().decode(octets).split("\f"); this.total = this.textes.length;
    }
    await this.aller(1);
  }
  /* Pages affichees ensemble : en double page, la couverture est seule, sauf si le document dit le contraire. */
  visibles(p = this.page) {
    if (!this.double) return [p];
    const debut = this.couverture ? (p === 1 ? 1 : p - (p % 2)) : p - ((p + 1) % 2);
    return this.couverture && debut === 1 ? [1] : [debut, debut + 1].filter((x) => x <= this.total);
  }
  async aller(p) { this.page = Math.max(1, Math.min(this.total, p)); await this.dessiner(true); }
  suivant() { const v = this.visibles(); return this.aller(v[v.length - 1] + 1); }
  precedent() { return this.aller(this.visibles()[0] - 1); }
  regler(double) { this.double = double; return this.dessiner(true); }
  async dessiner(annoncer) {
    const tour = ++this.tour, v = this.visibles(), gouttiere = 8;
    const largeur = Math.max(200, (this.zone.clientWidth - 32 - gouttiere * (v.length - 1)) / v.length);
    if (annoncer) this.dispatchEvent(new CustomEvent("pages", { detail: { pages: v } }));
    const feuilles = await Promise.all(v.map((n) => (this.doc ? this._pdf(n, largeur) : this._texte(n))));
    if (tour !== this.tour) return;
    this.zone.replaceChildren(...feuilles);
    if (annoncer) this.zone.scrollTop = 0;
    this.marquer(this.actif);
  }
  async _pdf(n, largeur) {
    const page = await this.doc.getPage(n), brut = page.getViewport({ scale: 1 }), k = largeur / brut.width;
    const vue = page.getViewport({ scale: k * Math.min(2, devicePixelRatio || 1) });
    const f = document.createElement("div"), c = document.createElement("canvas");
    f.className = "feuille"; f.style.width = `${largeur}px`; f.style.height = `${brut.height * k}px`;
    c.width = vue.width; c.height = vue.height; c.setAttribute("role", "img"); c.setAttribute("aria-label", `Page ${n}`);
    await page.render({ canvasContext: c.getContext("2d"), viewport: vue }).promise;
    f.append(c);
    for (const m of this.mentions.get(n) || []) {
      if (!m.cadre) continue;
      const [x0, y0, x1, y1] = m.cadre, b = this._bouton(m);
      b.className = "mention"; b.setAttribute("aria-label", m.nom);
      b.style.left = `${(x0 - 2) * k}px`; b.style.top = `${(y0 - 1.5) * k}px`; b.style.width = `${(x1 - x0 + 4) * k}px`; b.style.height = `${(y1 - y0 + 3) * k}px`;
      f.append(b);
    }
    return f;
  }
  _bouton(m) { const b = document.createElement("button"); b.type = "button"; b.dataset.lieu = m.id; b.title = m.nom; b.style.setProperty("--c", m.couleur); return b; }
  /* Texte simple : le mot se retrouve par la citation qui l'entoure. */
  _texte(n) {
    const P = this.textes[n - 1].trim().split(/\n\s*\n/).map((p) => espace(p).trim()), t = P.join(" "), prises = [];
    for (const m of this.mentions.get(n) || []) {
      const c = espace(m.citation).replace(/^\.\.\.|\.\.\.$/g, ""), forme = espace(m.forme), a = t.indexOf(c);
      let i = a < 0 ? -1 : t.indexOf(forme, a);
      while (i >= 0 && prises.some((p) => i < p.b && i + forme.length > p.a)) i = t.indexOf(forme, i + 1);
      if (i >= 0) prises.push({ a: i, b: i + forme.length, m });
    }
    const f = document.createElement("div"); f.className = "feuille texte"; let k = 0, debut = 0, coupe = 0;
    // la citation peut enjamber deux paragraphes : la recherche se fait sur le texte continu, les alineas reviennent a l'affichage
    const fins = P.map((p) => { debut += p.length + 1; return debut - 1; });
    const morceau = (a, b) => { let s = ""; for (; coupe < fins.length && fins[coupe] < b; coupe++) { s += t.slice(a, fins[coupe]) + "\n\n"; a = fins[coupe] + 1; } return s + t.slice(a, b); };
    for (const p of prises.sort((x, y) => x.a - y.a)) {
      const b = this._bouton(p.m); b.className = "mention en-ligne"; b.textContent = t.slice(p.a, p.b); f.append(morceau(k, p.a), b); k = p.b;
    }
    f.append(morceau(k, t.length)); return f;
  }
  marquer(id) {
    this.actif = id ?? null;
    let premier = null;
    for (const b of this.zone.querySelectorAll("[data-lieu]")) { const on = Number(b.dataset.lieu) === this.actif; b.classList.toggle("actif", on); if (on) premier ||= b; }
    premier?.scrollIntoView({ block: "nearest" });
  }
}
