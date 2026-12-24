// Composants maison : éléments HTML personnalisés, sans framework ni dépendance.
// Ils ne lisent que les variables --kit-* (avec des valeurs de repli) : le même composant prend le thème maison,
// la couleur d'un service, la peau d'un hôte ou un ThemeDef, selon les variables posées au-dessus de lui.
// Pas de Shadow DOM : le contenu reste dans la page, lisible par les lecteurs d'écran et stylable par l'hôte.

const CSS = `
/* Densité : « confort » par défaut (cibles de 44 px). « dense » est réservé aux vues de données (kanban, Gantt, calendrier) :
   cibles de 32 px au moins (WCAG 2.2 AA en demande 24), texte jamais sous 14 px, seules les graduations d'axe à 12 px. */
[data-densite=dense]{--m-cible:32px;--m-pas:6px}
:root{--m-cat-1:#0077bb;--m-cat-2:#33bbee;--m-cat-3:#009988;--m-cat-4:#ee7733;--m-cat-5:#cc3311;--m-cat-6:#ee3377;--m-cat-7:#bbbbbb}
m-bouton,m-champ,m-case,m-bascule,m-badge,m-alerte,m-carte,m-chiffre,m-onglets,m-accordeon,m-etapes,m-chargement,m-vide,m-entete,m-legende,m-menu,m-dialogue,m-toast,m-avatar,m-avatars,m-segment{font-family:var(--ff-texte,system-ui,sans-serif);color:var(--kit-texte,#1b1b1f)}
.m-btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;min-height:var(--m-cible,44px);padding:0 18px;border-radius:var(--rayon-moyen,8px);font:inherit;font-weight:600;font-size:15px;line-height:1;cursor:pointer;border:1.5px solid transparent;background:var(--kit-action,#3e5de7);color:var(--kit-action-texte,#fff);transition:background .15s,border-color .15s,box-shadow .15s}
.m-btn:hover,.m-btn.est-survol{background:var(--kit-action-survol,#3450d9)}
.m-btn:focus-visible,.m-btn.est-focus{outline:none;box-shadow:0 0 0 2px var(--kit-fond,#fff),0 0 0 4.5px var(--kit-focus,#3e5de7)}
.m-btn[data-variante=secondaire]{background:var(--kit-surface,#fff);color:var(--kit-texte,#1b1b1f);border-color:var(--kit-bord-champ,#8a8f99)}
.m-btn[data-variante=secondaire]:hover,.m-btn[data-variante=secondaire].est-survol{background:var(--kit-surface-2,#f1f2f5)}
.m-btn[data-variante=discret]{background:transparent;color:var(--kit-accent,#3e5de7)}
.m-btn[data-variante=discret]:hover,.m-btn[data-variante=discret].est-survol{background:var(--kit-accent-fond,#e8eefe)}
.m-btn[data-variante=danger]{background:var(--kit-alerte,#a04038);color:var(--kit-ton-erreur-sur,#fff)}
.m-btn[data-taille=petit]{min-height:36px;padding:0 12px;font-size:14px}
.m-btn:active{background:var(--kit-action-actif,var(--kit-action-survol,#3450d9))}
.m-btn:disabled{cursor:not-allowed;opacity:.5}
.m-btn[aria-busy=true]{cursor:progress}
.m-tourne{width:16px;height:16px;border-radius:50%;border:2.5px solid currentColor;border-right-color:transparent;animation:m-tourne .8s linear infinite;flex:none}
@keyframes m-tourne{to{transform:rotate(1turn)}}
@media (prefers-reduced-motion:reduce){.m-tourne{animation-duration:2.4s}}
.m-champ{display:grid;gap:6px;max-width:420px}
.m-champ label{font-weight:600;font-size:14.5px}.m-champ .m-req{color:var(--kit-alerte,#a04038)}
.m-champ .m-aide{font-size:14px;color:var(--kit-texte-2,#5b6070);margin:0}
.m-champ .m-err{font-size:14px;color:var(--kit-alerte,#a04038);margin:0;display:flex;gap:6px;align-items:flex-start;font-weight:600}
.m-saisie{font:inherit;font-size:15px;min-height:var(--m-cible,44px);padding:8px 12px;border-radius:var(--rayon-petit,4px);border:1.5px solid var(--kit-bord-champ,#8a8f99);background:var(--kit-surface,#fff);color:var(--kit-texte,#1b1b1f);width:100%;box-sizing:border-box}
textarea.m-saisie{min-height:88px;resize:vertical}
.m-saisie:focus-visible,.m-saisie.est-focus{outline:none;border-color:var(--kit-focus,#3e5de7);box-shadow:0 0 0 3px var(--kit-accent-fond,#e8eefe)}
.m-saisie[aria-invalid=true]{border-color:var(--kit-alerte,#a04038)}
.m-saisie:disabled{opacity:.55;cursor:not-allowed}
.m-case{display:inline-flex;gap:10px;align-items:center;min-height:var(--m-cible,44px);cursor:pointer;font-size:15px}
.m-case input{width:20px;height:20px;accent-color:var(--kit-action,#3e5de7);margin:0}
.m-bascule{display:inline-flex;gap:12px;align-items:center;min-height:var(--m-cible,44px);background:none;border:0;padding:0;font:inherit;font-size:15px;color:inherit;cursor:pointer}
.m-bascule .m-rail{width:42px;height:24px;border-radius:999px;background:var(--kit-bord-champ,#8a8f99);position:relative;transition:background .15s;flex:none}
.m-bascule .m-rail::after{content:'';position:absolute;top:3px;left:3px;width:18px;height:18px;border-radius:50%;background:var(--kit-surface,#fff);transition:transform .15s}
.m-bascule[aria-checked=true] .m-rail{background:var(--kit-action,#3e5de7)}
.m-bascule[aria-checked=true] .m-rail::after{transform:translateX(18px);background:var(--kit-action-texte,#fff)}
.m-bascule:focus-visible{outline:none}.m-bascule:focus-visible .m-rail,.m-bascule.est-focus .m-rail{box-shadow:0 0 0 2px var(--kit-fond,#fff),0 0 0 4.5px var(--kit-focus,#3e5de7)}
.m-badge{display:inline-flex;align-items:center;gap:5px;font-size:14px;font-weight:600;padding:2px 9px;border-radius:999px;background:var(--kit-surface-2,#f1f2f5);color:var(--kit-texte-2,#5b6070);border:1px solid var(--kit-bord,#dcdfe5)}
.m-alerte{display:grid;grid-template-columns:auto 1fr auto;gap:10px;align-items:start;padding:12px 14px;border-radius:var(--rayon-moyen,8px);background:var(--t-doux);border-left:4px solid var(--t-fort)}
.m-alerte .m-ico{color:var(--t-fort);margin-top:1px;display:flex}
.m-alerte[data-variante=contour]{background:var(--kit-surface,#fff);border:1.5px solid var(--t-fort);border-left-width:4px}
.m-alerte[data-variante=plein]{background:var(--t-plein);color:var(--t-sur);border-left-color:transparent}.m-alerte[data-variante=plein] .m-ico{color:inherit}
.m-alerte[data-variante=bandeau]{border-radius:0;border-left:0;border-top:3px solid var(--t-fort);padding:10px 16px}
.m-badge[data-ton]:not([data-ton=neutre]){background:var(--t-doux);color:var(--t-fort);border-color:transparent}
.m-badge[data-variante=contour]{background:transparent!important;border:1.5px solid var(--t-fort,var(--kit-bord-champ))!important}
.m-badge[data-variante=plein]{background:var(--t-plein,var(--kit-texte-2))!important;color:var(--t-sur,#fff)!important;border-color:transparent}
.m-badge .m-ico{display:flex}
[data-ton=succes]{--t-doux:var(--kit-ton-succes-doux,var(--kit-ok-fond,#e8f5ee));--t-fort:var(--kit-ton-succes-fort,var(--kit-ok,#16794a));--t-plein:var(--kit-ton-succes-plein,var(--kit-ok,#16794a));--t-sur:var(--kit-ton-succes-sur,#fff)}
[data-ton=attention]{--t-doux:var(--kit-ton-attention-doux,var(--kit-attention-fond,#fdf3e1));--t-fort:var(--kit-ton-attention-fort,var(--kit-attention,#8a5a00));--t-plein:var(--kit-ton-attention-plein,var(--kit-attention,#8a5a00));--t-sur:var(--kit-ton-attention-sur,#fff)}
[data-ton=erreur]{--t-doux:var(--kit-ton-erreur-doux,var(--kit-alerte-fond,#fbeaea));--t-fort:var(--kit-ton-erreur-fort,var(--kit-alerte,#a04038));--t-plein:var(--kit-ton-erreur-plein,var(--kit-alerte,#a04038));--t-sur:var(--kit-ton-erreur-sur,#fff)}
[data-ton=info]{--t-doux:var(--kit-ton-info-doux,var(--kit-info-fond,#e9f0fb));--t-fort:var(--kit-ton-info-fort,var(--kit-info,#2b5aa8));--t-plein:var(--kit-ton-info-plein,var(--kit-info,#2b5aa8));--t-sur:var(--kit-ton-info-sur,#fff)}
[data-ton=astuce]{--t-doux:var(--kit-ton-astuce-doux,#dff7f5);--t-fort:var(--kit-ton-astuce-fort,#03726e);--t-plein:var(--kit-ton-astuce-plein,#03726e);--t-sur:var(--kit-ton-astuce-sur,#fff)}
[data-ton=ia]{--t-doux:var(--kit-ton-ia-doux,#f1eefe);--t-fort:var(--kit-ton-ia-fort,#6a51a4);--t-plein:var(--kit-ton-ia-plein,#6a51a4);--t-sur:var(--kit-ton-ia-sur,#fff)}
[data-ton=nouveau]{--t-doux:var(--kit-ton-nouveau-doux,#ffebea);--t-fort:var(--kit-ton-nouveau-fort,#b02736);--t-plein:var(--kit-ton-nouveau-plein,#b02736);--t-sur:var(--kit-ton-nouveau-sur,#fff)}
[data-ton=encours]{--t-doux:var(--kit-ton-encours-doux,var(--kit-accent-fond,#eaf0ff));--t-fort:var(--kit-ton-encours-fort,var(--kit-accent,#3354d1));--t-plein:var(--kit-ton-encours-plein,var(--kit-action,#3354d1));--t-sur:var(--kit-ton-encours-sur,var(--kit-action-texte,#fff))}
[data-ton=archive]{--t-doux:var(--kit-ton-archive-doux,var(--kit-surface-2,#eef0f4));--t-fort:var(--kit-ton-archive-fort,var(--kit-texte-2,#60636a));--t-plein:var(--kit-ton-archive-plein,var(--kit-texte-2,#60636a));--t-sur:var(--kit-ton-archive-sur,var(--kit-surface,#fff))}
[data-ton=accent]{--t-doux:var(--kit-ton-accent-doux,var(--kit-accent-fond,#eaf0ff));--t-fort:var(--kit-ton-accent-fort,var(--kit-accent,#3354d1));--t-plein:var(--kit-ton-accent-plein,var(--kit-action,#3354d1));--t-sur:var(--kit-ton-accent-sur,var(--kit-action-texte,#fff))}
.m-alerte strong{display:block;margin-bottom:2px}.m-alerte p{margin:0;font-size:14.5px}
.m-alerte .m-fermer{background:none;border:0;color:inherit;cursor:pointer;width:32px;height:32px;border-radius:6px;font-size:18px;line-height:1}
.m-alerte .m-fermer:focus-visible{outline:2px solid var(--kit-focus,#3e5de7)}
.m-carte{display:block;background:var(--kit-surface,#fff);border:1px solid var(--kit-bord,#dcdfe5);border-radius:var(--rayon-grand,12px);padding:18px;position:relative}
.m-carte h3{margin:0 0 6px;font-size:16.5px;font-family:var(--ff-titre,inherit)}
.m-carte p{margin:0;color:var(--kit-texte-2,#5b6070);font-size:14.5px}
.m-carte a.m-lien-carte{color:inherit;text-decoration:none}.m-carte a.m-lien-carte::after{content:'';position:absolute;inset:0;border-radius:inherit}
.m-carte:has(a.m-lien-carte:hover){border-color:var(--kit-bord-champ,#8a8f99)}
.m-carte:has(a.m-lien-carte:focus-visible){box-shadow:0 0 0 2px var(--kit-fond,#fff),0 0 0 4.5px var(--kit-focus,#3e5de7)}
.m-carte a.m-lien-carte:focus-visible{outline:none}
.m-chiffre{display:block;background:var(--kit-surface,#fff);border:1px solid var(--kit-bord,#dcdfe5);border-radius:var(--rayon-moyen,8px);padding:14px 16px}
.m-chiffre .m-valeur{font-size:30px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--kit-accent,#3e5de7);line-height:1.1}
.m-chiffre .m-libelle{font-size:14px;color:var(--kit-texte-2,#5b6070)}
.m-chiffre .m-evol{font-size:14px;font-weight:600}.m-evol[data-sens=hausse]{color:var(--kit-ok,#16794a)}.m-evol[data-sens=baisse]{color:var(--kit-alerte,#a04038)}
.m-onglets [role=tablist]{display:flex;gap:2px;border-bottom:1px solid var(--kit-bord,#dcdfe5);overflow-x:auto}
.m-onglets [role=tab]{font:inherit;font-size:14.5px;background:none;border:0;border-bottom:2.5px solid transparent;padding:10px 14px;min-height:var(--m-cible,44px);color:var(--kit-texte-2,#5b6070);cursor:pointer;white-space:nowrap}
.m-onglets [role=tab][aria-selected=true]{color:var(--kit-texte,#1b1b1f);border-bottom-color:var(--kit-action,#3e5de7);font-weight:600}
.m-onglets [role=tab]:focus-visible{outline:2px solid var(--kit-focus,#3e5de7);outline-offset:-2px;border-radius:4px}
.m-onglets [role=tabpanel]{padding:14px 2px}
.m-onglets [role=tabpanel]:focus-visible{outline:2px solid var(--kit-focus,#3e5de7);outline-offset:2px}
.m-accordeon details{border:1px solid var(--kit-bord,#dcdfe5);border-radius:var(--rayon-moyen,8px);background:var(--kit-surface,#fff)}
.m-accordeon summary{cursor:pointer;padding:12px 14px;font-weight:600;min-height:20px;list-style:none;display:flex;justify-content:space-between;gap:10px}
.m-accordeon summary::-webkit-details-marker{display:none}
.m-accordeon summary::after{content:'+';color:var(--kit-accent,#3e5de7);font-weight:700}.m-accordeon details[open] summary::after{content:'−'}
.m-accordeon summary:focus-visible{outline:2px solid var(--kit-focus,#3e5de7);outline-offset:-2px;border-radius:inherit}
.m-accordeon .m-corps{padding:0 14px 14px;color:var(--kit-texte-2,#5b6070);font-size:14.5px}
.m-etapes ol{list-style:none;counter-reset:e;padding:0;margin:0;display:grid;gap:10px}
.m-etapes li{counter-increment:e;display:grid;grid-template-columns:28px 1fr;gap:10px;align-items:start}
.m-etapes li::before{content:counter(e);width:28px;height:28px;border-radius:50%;display:grid;place-items:center;background:var(--kit-action,#3e5de7);color:var(--kit-action-texte,#fff);font-weight:700;font-size:14px}
.m-etapes li[data-etat=fait]::before{content:'✓';background:var(--kit-ok,#16794a);color:var(--kit-ton-succes-sur,#fff)}
.m-etapes li[data-etat=avenir]::before{background:var(--kit-surface-2,#f1f2f5);color:var(--kit-texte-2,#5b6070);box-shadow:inset 0 0 0 1.5px var(--kit-bord-champ,#8a8f99)}
.m-chargement{display:inline-flex;gap:10px;align-items:center;color:var(--kit-texte-2,#5b6070);font-size:14.5px}
.m-chargement .m-tourne{color:var(--kit-action,#3e5de7)}
.m-vide{display:grid;justify-items:center;text-align:center;gap:8px;padding:28px 16px;border:1.5px dashed var(--kit-bord,#dcdfe5);border-radius:var(--rayon-grand,12px);color:var(--kit-texte-2,#5b6070)}
.m-vide strong{color:var(--kit-texte,#1b1b1f);font-size:16px}
.m-entete{display:flex;align-items:center;gap:12px;padding:10px 16px;background:var(--kit-surface,#fff);border-bottom:1px solid var(--kit-bord,#dcdfe5);font-weight:700;font-size:14.5px}
.m-entete .m-nom{font-weight:600;padding-left:12px;border-left:1px solid var(--kit-bord,#dcdfe5)}
.m-legende{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:14px;color:var(--kit-texte-2,#5b6070)}
.m-legende span{display:inline-flex;align-items:center;gap:6px}.m-legende i{width:12px;height:12px;border-radius:3px;display:inline-block;box-shadow:inset 0 0 0 1px var(--kit-texte,#1b1b1f)}
.m-tableau{border-collapse:collapse;font-size:14.5px;width:100%;font-variant-numeric:tabular-nums}
.m-tableau th{text-align:left;font-weight:600;background:var(--kit-surface-2,#f1f2f5);color:var(--kit-texte,#1b1b1f)}
.m-tableau th,.m-tableau td{padding:9px 12px;border-bottom:1px solid var(--kit-bord,#dcdfe5)}
.m-tableau td.num,.m-tableau th.num{text-align:right}
.m-tableau tbody tr:hover{background:var(--kit-accent-fond,#e8eefe)}
.m-carte .m-carte-corps{display:grid;gap:8px;color:var(--kit-texte-2,#5b6070);font-size:14.5px}
/* Dans une carte entièrement cliquable, ce qui se manipule passe au-dessus du lien étiré. */
.m-carte :is(button,input,select,textarea,a:not(.m-lien-carte),.m-menu){position:relative;z-index:1}
[data-densite=dense] .m-carte{padding:12px}
.m-carte[data-repere]{border-left:4px solid var(--m-repere)}
.m-menu{position:relative;display:inline-block}
.m-menu .m-btn[aria-expanded=true]{background:var(--kit-surface-2,#f1f2f5)}
.m-menu .m-btn[data-icone]{padding:0;width:var(--m-cible,44px)}
.m-menu ul[role=menu]{position:absolute;z-index:30;top:calc(100% + 4px);left:0;min-width:13rem;max-width:min(22rem,90vw);margin:0;padding:4px;list-style:none;background:var(--kit-surface,#fff);color:var(--kit-texte,#1b1b1f);border:1px solid var(--kit-bord-champ,#8a8f99);border-radius:var(--rayon-moyen,8px);box-shadow:0 10px 28px -10px var(--kit-ombre,rgba(0,0,0,.35))}
.m-menu[data-aligne=droite] ul[role=menu]{left:auto;right:0}
.m-menu [role^=menuitem]{display:flex;align-items:center;gap:10px;min-height:var(--m-cible,44px);padding:0 12px;border-radius:var(--rayon-petit,4px);cursor:pointer;font-size:15px;outline:none}
.m-menu [role^=menuitem]:hover,.m-menu [role^=menuitem]:focus{background:var(--kit-accent-fond,#e8eefe)}
.m-menu [role^=menuitem]:focus-visible{box-shadow:inset 0 0 0 2px var(--kit-focus,#3e5de7)}
.m-menu [role^=menuitem][aria-disabled=true]{opacity:.5;cursor:default}
.m-menu [role^=menuitem][data-danger]{color:var(--kit-alerte,#a04038)}
.m-menu .m-coche{width:18px;flex:none;text-align:center;color:var(--kit-accent,#3e5de7);font-weight:700}
.m-menu [role=separator]{height:1px;margin:4px 6px;background:var(--kit-bord,#dcdfe5)}
.m-menu .m-groupe{padding:8px 12px 4px;font-size:14px;font-weight:700;color:var(--kit-texte-2,#5b6070)}
dialog.m-dialogue{border:0;padding:0;border-radius:var(--rayon-grand,12px);background:var(--kit-surface,#fff);color:var(--kit-texte,#1b1b1f);width:min(28rem,calc(100vw - 32px));box-shadow:0 24px 60px -20px var(--kit-ombre,rgba(0,0,0,.45))}
dialog.m-dialogue::backdrop{background:var(--kit-ombre,rgba(0,0,0,.35))}
.m-dialogue .m-dialogue-corps{padding:22px 22px 8px}
.m-dialogue h2{margin:0 0 8px;font-family:var(--ff-titre,inherit);font-size:20px;line-height:1.25}
.m-dialogue p{margin:0;color:var(--kit-texte-2,#5b6070);font-size:15px}
.m-dialogue .m-dialogue-actions{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;padding:16px 22px 20px}
.m-toasts{position:fixed;z-index:40;left:50%;bottom:16px;transform:translateX(-50%);display:grid;gap:8px;width:min(30rem,calc(100vw - 24px));pointer-events:none}
.m-toasts>*{pointer-events:auto;box-shadow:0 10px 28px -12px var(--kit-ombre,rgba(0,0,0,.35));border-radius:var(--rayon-moyen,8px)}
.m-toasts .m-alerte{background:var(--kit-surface,#fff)}
.m-avatar{--a:var(--m-cat-1);display:inline-grid;place-items:center;flex:none;width:30px;height:30px;border-radius:50%;background:var(--kit-surface,#fff);color:var(--kit-texte,#1b1b1f);box-shadow:inset 0 0 0 2.5px var(--a);font-size:14px;font-weight:700;letter-spacing:-.02em;line-height:1;user-select:none}
[data-densite=dense] .m-avatar{width:26px;height:26px}
.m-avatars{display:inline-flex;align-items:center}
.m-avatars .m-avatar+.m-avatar,.m-avatars .m-plus{margin-left:-3px}
.m-avatars .m-avatar{outline:2px solid var(--kit-surface,#fff)}
.m-avatars .m-plus{display:inline-grid;place-items:center;min-width:30px;height:30px;padding:0 6px;border-radius:999px;background:var(--kit-surface-2,#f1f2f5);color:var(--kit-texte,#1b1b1f);font-size:14px;font-weight:700;outline:2px solid var(--kit-surface,#fff);box-sizing:border-box}
[data-densite=dense] .m-avatars .m-plus{height:26px;min-width:26px}
.m-segment{display:inline-flex;flex-wrap:wrap;gap:2px;padding:2px;border:1.5px solid var(--kit-bord-champ,#8a8f99);border-radius:var(--rayon-moyen,8px);background:var(--kit-surface,#fff)}
.m-segment [role=radio]{font:inherit;font-size:15px;font-weight:600;min-height:calc(var(--m-cible,44px) - 4px);padding:0 14px;border:0;border-radius:calc(var(--rayon-moyen,8px) - 2px);background:transparent;color:var(--kit-texte-2,#5b6070);cursor:pointer}
.m-segment [role=radio]:hover{color:var(--kit-texte,#1b1b1f);background:var(--kit-surface-2,#f1f2f5)}
.m-segment [role=radio][aria-checked=true]{background:var(--kit-action,#3e5de7);color:var(--kit-action-texte,#fff)}
.m-segment [role=radio]:focus-visible{outline:2px solid var(--kit-focus,#3e5de7);outline-offset:1px}
.m-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
`;

const ICONES = {
  info: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 9v5M10 6.2v.1" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  succes: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M6.2 10.3l2.6 2.6 5-5.2" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  attention: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 2.5l8 14.5H2z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M10 8v4.2M10 14.6v.1" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  erreur: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M7 7l6 6M13 7l-6 6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
};
Object.assign(ICONES, {
  astuce: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M7 14.5h6M8 17.5h4M10 2.5a5.5 5.5 0 0 0-3.2 10l.2 2h6l.2-2a5.5 5.5 0 0 0-3.2-10z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
  ia: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M9 2.5l1.6 4.4L15 8.5l-4.4 1.6L9 14.5l-1.6-4.4L3 8.5l4.4-1.6zM15.5 12.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>',
  nouveau: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 2.5l2.2 4.6 5 .7-3.6 3.5.9 5-4.5-2.4-4.5 2.4.9-5L2.8 7.8l5-.7z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
  encours: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="10" cy="10" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 5.5V10l3 2" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  archive: '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><rect x="2.5" y="3.5" width="15" height="4" rx="1" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M4 7.5v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1v-8M8 11h4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
});
const LIBELLE_TON = { info: 'Information', succes: 'Réussite', attention: 'Attention', erreur: 'Erreur', astuce: 'Conseil', ia: 'Proposé par un agent', nouveau: 'Nouveauté', encours: 'En cours', archive: 'Archivé' };

let n = 0;
const uid = p => `${p}-${++n}`;
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
// Une couleur qui finit dans un style : #rgb, #rrggbb ou une variable --m-cat-N, rien d'autre.
const couleurSure = c => typeof c === 'string' && (/^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(c.trim()) ? c.trim() : /^var\(--m-cat-[1-7]\)$/.test(c.trim()) ? c.trim() : '');

export function installerStyles(doc = document) {
  if (doc.getElementById('m-composants')) return;
  const st = doc.createElement('style'); st.id = 'm-composants'; st.textContent = CSS; doc.head.prepend(st);
}

// Un élément ne se construit qu'une fois, puis réagit à ses attributs.
class Base extends HTMLElement {
  connectedCallback() { if (!this._fait) { this._fait = true; installerStyles(this.ownerDocument); this.construire(); } }
}

class MBouton extends Base {
  static observedAttributes = ['chargement', 'desactive', 'variante', 'taille'];
  construire() {
    const b = document.createElement('button');
    b.type = this.getAttribute('type') || 'button'; b.className = 'm-btn';
    const t = document.createElement('span'); t.append(...this.childNodes); b.append(t);
    this.append(b); this._b = b; this.maj();
  }
  attributeChangedCallback() { if (this._b) this.maj(); }
  maj() {
    const b = this._b;
    b.dataset.variante = this.getAttribute('variante') || 'principal';
    if (this.hasAttribute('taille')) b.dataset.taille = this.getAttribute('taille');
    b.disabled = this.hasAttribute('desactive');
    const ch = this.hasAttribute('chargement');
    b.setAttribute('aria-busy', String(ch));
    b.querySelector('.m-tourne')?.remove();
    if (ch) { const s = document.createElement('span'); s.className = 'm-tourne'; s.setAttribute('aria-hidden', 'true'); b.prepend(s); }
  }
}

class MChamp extends Base {
  construire() {
    const id = uid('champ'), idAide = id + '-aide', idErr = id + '-err';
    const type = this.getAttribute('type') || 'text';
    const aide = this.getAttribute('aide'), err = this.getAttribute('erreur'), req = this.hasAttribute('requis');
    const options = [...this.querySelectorAll('option')].map(o => o.outerHTML).join('');
    const decrit = [aide && idAide, err && idErr].filter(Boolean).join(' ');
    const attrs = `id="${id}" class="m-saisie" ${req ? 'required aria-required="true"' : ''} ${err ? 'aria-invalid="true"' : ''} ${decrit ? `aria-describedby="${decrit}"` : ''} ${this.hasAttribute('desactive') ? 'disabled' : ''} ${this.getAttribute('valeur') ? `value="${esc(this.getAttribute('valeur'))}"` : ''} ${this.getAttribute('indice') ? `placeholder="${esc(this.getAttribute('indice'))}"` : ''}`;
    const saisie = type === 'select' ? `<select ${attrs}>${options}</select>` : type === 'textarea' ? `<textarea ${attrs}></textarea>` : `<input type="${esc(type)}" ${attrs}>`;
    this.innerHTML = `<div class="m-champ"><label for="${id}"${this.hasAttribute('libelle-masque') ? ' class="m-sr"' : ''}>${esc(this.getAttribute('libelle'))}${req ? ' <span class="m-req" aria-hidden="true">*</span>' : ''}</label>
      ${aide ? `<p class="m-aide" id="${idAide}">${esc(aide)}</p>` : ''}${saisie}
      ${err ? `<p class="m-err" id="${idErr}">${ICONES.erreur.replace('20" height="20', '16" height="16')}<span>${esc(err)}</span></p>` : ''}</div>`;
  }
}

class MCase extends Base {
  construire() {
    this.innerHTML = `<label class="m-case"><input type="checkbox" ${this.hasAttribute('coche') ? 'checked' : ''} ${this.hasAttribute('desactive') ? 'disabled' : ''}><span>${esc(this.getAttribute('libelle'))}</span></label>`;
  }
}

// Bascule : role="switch", Espace et Entrée basculent (le bouton natif les gère).
class MBascule extends Base {
  construire() {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'm-bascule'; b.setAttribute('role', 'switch');
    b.setAttribute('aria-checked', String(this.hasAttribute('active')));
    b.innerHTML = `<span class="m-rail" aria-hidden="true"></span><span>${esc(this.getAttribute('libelle'))}</span>`;
    b.addEventListener('click', () => {
      const v = b.getAttribute('aria-checked') !== 'true';
      b.setAttribute('aria-checked', String(v)); this.toggleAttribute('active', v);
      this.dispatchEvent(new CustomEvent('change', { detail: { active: v }, bubbles: true }));
    });
    this.replaceChildren(b);
  }
}

class MBadge extends Base {
  construire() {
    const s = document.createElement('span'); s.className = 'm-badge'; s.dataset.ton = this.getAttribute('ton') || 'neutre';
    if (this.hasAttribute('variante')) s.dataset.variante = this.getAttribute('variante');
    if (this.hasAttribute('icone') && ICONES[s.dataset.ton]) s.insertAdjacentHTML('afterbegin', `<span class="m-ico">${ICONES[s.dataset.ton].replace(/width="20" height="20"/, 'width="13" height="13"')}</span>`);
    s.append(...this.childNodes); this.append(s);
  }
}

// Alerte : l'erreur interrompt (role=alert), les autres s'annoncent poliment (role=status).
// La couleur n'est jamais seule : icône et libellé du ton, lu par les lecteurs d'écran.
class MAlerte extends Base {
  construire() {
    const ton = this.getAttribute('ton') || 'info';
    const d = document.createElement('div'); d.className = 'm-alerte'; d.dataset.ton = ton;
    if (this.hasAttribute('variante')) d.dataset.variante = this.getAttribute('variante');
    d.setAttribute('role', ton === 'erreur' ? 'alert' : 'status');
    const corps = document.createElement('div');
    corps.innerHTML = `<strong><span class="m-sr">${LIBELLE_TON[ton]} : </span>${esc(this.getAttribute('titre') || LIBELLE_TON[ton])}</strong>`;
    const p = document.createElement('p'); p.append(...this.childNodes); corps.append(p);
    d.innerHTML = `<span class="m-ico">${ICONES[ton]}</span>`; d.append(corps);
    if (this.hasAttribute('fermable')) {
      const f = document.createElement('button'); f.type = 'button'; f.className = 'm-fermer'; f.setAttribute('aria-label', 'Fermer le message'); f.textContent = '×';
      f.addEventListener('click', () => this.remove()); d.append(f);
    }
    this.append(d);
  }
}

// Carte : si elle a un lien, toute la carte est cliquable mais un seul arrêt de tabulation (le titre).
class MCarte extends Base {
  construire() {
    const lien = this.getAttribute('lien'), titre = this.getAttribute('titre');
    const d = document.createElement('div'); d.className = 'm-carte';
    const repere = couleurSure(this.getAttribute('repere'));
    if (repere) { d.dataset.repere = ''; d.style.setProperty('--m-repere', repere); }
    if (titre) d.innerHTML = `<h3>${lien ? `<a class="m-lien-carte" href="${esc(lien)}">${esc(titre)}</a>` : esc(titre)}</h3>`;
    // Un contenu riche (badges, menu, personnes) va dans un bloc, pas dans un paragraphe.
    const p = document.createElement(this.hasAttribute('riche') ? 'div' : 'p'); if (this.hasAttribute('riche')) p.className = 'm-carte-corps';
    p.append(...this.childNodes); d.append(p);
    this.append(d);
  }
}

class MChiffre extends Base {
  construire() {
    const evol = this.getAttribute('evolution');
    const sens = evol ? (evol.trim().startsWith('-') || evol.trim().startsWith('−') ? 'baisse' : 'hausse') : null;
    this.innerHTML = `<div class="m-chiffre"><div class="m-valeur">${esc(this.getAttribute('valeur'))}</div><div class="m-libelle">${esc(this.getAttribute('libelle'))}</div>
      ${evol ? `<div class="m-evol" data-sens="${sens}"><span aria-hidden="true">${sens === 'hausse' ? '▲' : '▼'}</span> ${esc(evol)} <span class="m-sr">${sens === 'hausse' ? 'en hausse' : 'en baisse'}</span></div>` : ''}</div>`;
  }
}

// Onglets : motif ARIA « tabs » avec activation automatique ; ← → Début Fin déplacent le focus.
class MOnglets extends Base {
  construire() {
    const panneaux = [...this.querySelectorAll(':scope > m-onglet')];
    const wrap = document.createElement('div'); wrap.className = 'm-onglets';
    const liste = document.createElement('div'); liste.setAttribute('role', 'tablist');
    if (this.getAttribute('libelle')) liste.setAttribute('aria-label', this.getAttribute('libelle'));
    const onglets = panneaux.map((p, i) => {
      const id = uid('onglet');
      const t = document.createElement('button'); t.type = 'button'; t.setAttribute('role', 'tab'); t.id = id + '-t';
      t.textContent = p.getAttribute('libelle'); t.setAttribute('aria-controls', id);
      const panel = document.createElement('div'); panel.setAttribute('role', 'tabpanel'); panel.id = id; panel.setAttribute('aria-labelledby', t.id); panel.tabIndex = 0;
      panel.append(...p.childNodes); p.remove();
      liste.append(t); return [t, panel];
    });
    wrap.append(liste, ...onglets.map(o => o[1]));
    const choisir = (i, focus) => onglets.forEach(([t, p], j) => {
      t.setAttribute('aria-selected', String(i === j)); t.tabIndex = i === j ? 0 : -1; p.hidden = i !== j;
      if (i === j && focus) t.focus();
    });
    liste.addEventListener('click', e => { const i = onglets.findIndex(([t]) => t === e.target.closest('[role=tab]')); if (i >= 0) choisir(i); });
    liste.addEventListener('keydown', e => {
      const i = onglets.findIndex(([t]) => t === document.activeElement || t === e.target); if (i < 0) return;
      const k = { ArrowRight: (i + 1) % onglets.length, ArrowLeft: (i - 1 + onglets.length) % onglets.length, Home: 0, End: onglets.length - 1 }[e.key];
      if (k !== undefined) { e.preventDefault(); choisir(k, true); }
    });
    choisir(0);
    this.append(wrap);
  }
}
class MOnglet extends HTMLElement {}

// Accordéon : details/summary natifs, donc clavier et lecteurs d'écran sans script.
class MAccordeon extends Base {
  construire() {
    const d = document.createElement('div'); d.className = 'm-accordeon';
    const det = document.createElement('details'); if (this.hasAttribute('ouvert')) det.open = true;
    det.innerHTML = `<summary>${esc(this.getAttribute('libelle'))}</summary>`;
    const c = document.createElement('div'); c.className = 'm-corps'; c.append(...this.childNodes); det.append(c);
    d.append(det); this.append(d);
  }
}

class MEtapes extends Base {
  construire() {
    const ol = this.querySelector('ol') || document.createElement('ol');
    const d = document.createElement('div'); d.className = 'm-etapes'; d.append(ol);
    ol.querySelectorAll('li').forEach(li => { const e = li.dataset.etat; if (e) li.insertAdjacentHTML('beforeend', `<span class="m-sr"> (${e === 'fait' ? 'faite' : e === 'avenir' ? 'à venir' : 'en cours'})</span>`); if (e === 'encours') li.setAttribute('aria-current', 'step'); });
    this.append(d);
  }
}

class MChargement extends Base {
  construire() { this.innerHTML = `<span class="m-chargement" role="status"><span class="m-tourne" aria-hidden="true"></span><span>${esc(this.getAttribute('libelle') || 'Chargement…')}</span></span>`; }
}

class MVide extends Base {
  construire() {
    const d = document.createElement('div'); d.className = 'm-vide';
    d.innerHTML = `<svg viewBox="0 0 40 40" width="40" height="40" aria-hidden="true"><rect x="6" y="9" width="28" height="22" rx="4" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M6 15h28" stroke="currentColor" stroke-width="1.8"/></svg><strong>${esc(this.getAttribute('titre'))}</strong>`;
    const p = document.createElement('div'); p.append(...this.childNodes); d.append(p); this.append(d);
  }
}

// En-tête de marque : trois carrés bleus fixes, le quatrième prend --marque-coin (couleur du service ou rouge de la marque).
class MEntete extends Base {
  construire() {
    this.innerHTML = `<div class="m-entete"><svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><rect x="1" y="1" width="8" height="8" rx="1.5" fill="var(--marque-coin,#c83f49)"/><rect x="11" y="1" width="8" height="8" rx="1.5" fill="var(--marque-principale,#3e5de7)"/><rect x="1" y="11" width="8" height="8" rx="1.5" fill="var(--marque-principale,#3e5de7)"/><rect x="11" y="11" width="8" height="8" rx="1.5" fill="var(--marque-principale,#3e5de7)" opacity=".55"/></svg><span>nic01asFr</span><span class="m-nom">${esc(this.getAttribute('nom'))}</span></div>`;
  }
}

class MLegende extends Base {
  construire() {
    const items = [...this.querySelectorAll('[data-couleur]')].map(s => `<span><i style="background:${esc(s.dataset.couleur)}"></i>${esc(s.textContent)}</span>`).join('');
    this.innerHTML = `<div class="m-legende" role="list" aria-label="${esc(this.getAttribute('libelle') || 'Légende')}">${items.replace(/<span>/g, '<span role="listitem">')}</div>`;
  }
}


/* ---------- Menu : motif ARIA « menu button ». Entrée, Espace, ↓ ouvrent ; ↑ ↓ Début Fin et une lettre déplacent ;
   Échap ferme et rend le focus au bouton. Les entrées sont des <m-item> : valeur, case (coché ou non), groupe (un seul coché),
   danger, desactive ; <m-sep> sépare ; <m-titre> nomme un groupe. Événement « choix » : { valeur, coche }. ---------- */
class MMenu extends Base {
  construire() {
    const sources = [...this.children].filter(e => /^M-(ITEM|SEP|TITRE)$/.test(e.tagName));
    const id = uid('menu'), icone = this.hasAttribute('icone');
    const w = document.createElement('div'); w.className = 'm-menu';
    if (this.getAttribute('aligne') === 'droite') w.dataset.aligne = 'droite';
    const b = document.createElement('button'); b.type = 'button'; b.className = 'm-btn'; b.dataset.variante = this.getAttribute('variante') || 'secondaire';
    if (this.hasAttribute('taille')) b.dataset.taille = this.getAttribute('taille');
    b.setAttribute('aria-haspopup', 'menu'); b.setAttribute('aria-expanded', 'false'); b.setAttribute('aria-controls', id);
    if (icone) { b.dataset.icone = ''; b.setAttribute('aria-label', this.getAttribute('libelle') || 'Plus d’actions'); b.innerHTML = '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><circle cx="4.5" cy="10" r="1.7" fill="currentColor"/><circle cx="10" cy="10" r="1.7" fill="currentColor"/><circle cx="15.5" cy="10" r="1.7" fill="currentColor"/></svg>'; }
    else b.innerHTML = `<span>${esc(this.getAttribute('libelle') || 'Menu')}</span><svg viewBox="0 0 20 20" width="16" height="16" aria-hidden="true"><path d="m5 8 5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`;
    const ul = document.createElement('ul'); ul.setAttribute('role', 'menu'); ul.id = id; ul.hidden = true;
    ul.setAttribute('aria-label', this.getAttribute('libelle') || 'Actions');
    for (const s of sources) {
      const li = document.createElement('li');
      if (s.tagName === 'M-SEP') li.setAttribute('role', 'separator');
      else if (s.tagName === 'M-TITRE') { li.setAttribute('role', 'presentation'); li.className = 'm-groupe'; li.textContent = s.textContent; }
      else {
        const casee = s.hasAttribute('case'), groupe = s.getAttribute('groupe');
        li.setAttribute('role', casee ? 'menuitemcheckbox' : groupe ? 'menuitemradio' : 'menuitem');
        li.tabIndex = -1; li.dataset.valeur = s.getAttribute('valeur') ?? s.textContent.trim();
        if (groupe) li.dataset.groupe = groupe;
        if (casee || groupe) li.setAttribute('aria-checked', String(s.hasAttribute('coche')));
        if (s.hasAttribute('danger')) li.dataset.danger = '';
        if (s.hasAttribute('desactive')) li.setAttribute('aria-disabled', 'true');
        li.innerHTML = (casee || groupe ? '<span class="m-coche" aria-hidden="true"></span>' : '') + `<span>${esc(s.textContent.trim())}</span>`;
      }
      ul.append(li);
    }
    sources.forEach(s => s.remove());
    w.append(b, ul); this.append(w);
    const items = () => [...ul.querySelectorAll('[role^=menuitem]:not([aria-disabled=true])')];
    const cocher = () => ul.querySelectorAll('[aria-checked]').forEach(li => { li.querySelector('.m-coche').textContent = li.getAttribute('aria-checked') === 'true' ? '✓' : ''; });
    cocher();
    const ouvrir = (ou) => { ul.hidden = false; b.setAttribute('aria-expanded', 'true'); const l = items(); (ou === 'fin' ? l[l.length - 1] : l[0])?.focus(); };
    const fermer = (rendre) => { if (ul.hidden) return; ul.hidden = true; b.setAttribute('aria-expanded', 'false'); if (rendre) b.focus(); };
    const activer = (li) => {
      if (!li || li.getAttribute('aria-disabled') === 'true') return;
      const role = li.getAttribute('role');
      if (role === 'menuitemcheckbox') li.setAttribute('aria-checked', String(li.getAttribute('aria-checked') !== 'true'));
      if (role === 'menuitemradio') ul.querySelectorAll(`[data-groupe="${CSS_esc(li.dataset.groupe)}"]`).forEach(x => x.setAttribute('aria-checked', String(x === li)));
      cocher(); fermer(true);
      this.dispatchEvent(new CustomEvent('choix', { bubbles: true, detail: { valeur: li.dataset.valeur, coche: li.getAttribute('aria-checked') === 'true' } }));
    };
    b.addEventListener('click', () => ul.hidden ? ouvrir() : fermer(true));
    b.addEventListener('keydown', e => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); ouvrir(e.key === 'ArrowUp' ? 'fin' : 'debut'); } });
    ul.addEventListener('click', e => activer(e.target.closest('[role^=menuitem]')));
    ul.addEventListener('keydown', e => {
      const l = items(), i = l.indexOf(document.activeElement);
      const aller = j => { e.preventDefault(); l[(j + l.length) % l.length]?.focus(); };
      if (e.key === 'ArrowDown') aller(i + 1); else if (e.key === 'ArrowUp') aller(i - 1);
      else if (e.key === 'Home') aller(0); else if (e.key === 'End') aller(l.length - 1);
      else if (e.key === 'Escape') { e.preventDefault(); fermer(true); }
      else if (e.key === 'Tab') fermer(false);
      else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activer(document.activeElement); }
      else if (e.key.length === 1) { const k = l.findIndex((x, j) => j > i && x.textContent.trim().toLowerCase().startsWith(e.key.toLowerCase())); const k2 = k >= 0 ? k : l.findIndex(x => x.textContent.trim().toLowerCase().startsWith(e.key.toLowerCase())); if (k2 >= 0) aller(k2); }
    });
    this._dehors = e => { if (!this.contains(e.target)) fermer(false); };
  }
  connectedCallback() { super.connectedCallback(); if (this._dehors && !this._ecoute) { this.ownerDocument.addEventListener('pointerdown', this._dehors); } this._ecoute = true; }
  disconnectedCallback() { if (this._dehors) this.ownerDocument.removeEventListener('pointerdown', this._dehors); this._ecoute = false; }
}
const CSS_esc = s => String(s).replace(/["\\]/g, '\\$&');

/* ---------- Dialogue : <dialog> natif (piège du focus, Échap, retour du focus). demander({ titre, texte, confirmer, annuler, danger })
   rend une promesse : true si confirmé. Pour une action destructrice, le focus part sur « Annuler ». ---------- */
class MDialogue extends Base {
  construire() {
    const id = uid('dlg'), d = document.createElement('dialog'); d.className = 'm-dialogue';
    d.setAttribute('aria-labelledby', id + '-t'); d.setAttribute('aria-describedby', id + '-p');
    d.innerHTML = `<div class="m-dialogue-corps"><h2 id="${id}-t"></h2><p id="${id}-p"></p></div><div class="m-dialogue-actions"></div>`;
    this.append(d); this._d = d;
  }
  demander({ titre = 'Confirmer', texte = '', confirmer = 'Confirmer', annuler = 'Annuler', danger = false } = {}) {
    if (!this._d) this.connectedCallback();
    const d = this._d; d.querySelector('h2').textContent = titre; d.querySelector('p').textContent = texte;
    const actions = d.querySelector('.m-dialogue-actions');
    actions.innerHTML = `<m-bouton variante="secondaire" data-r="non">${esc(annuler)}</m-bouton><m-bouton variante="${danger ? 'danger' : 'principal'}" data-r="oui">${esc(confirmer)}</m-bouton>`;
    return new Promise(resolve => {
      const finir = r => { d.removeEventListener('close', surFerme); if (d.open) d.close(); resolve(r); };
      const surFerme = () => finir(false);
      d.addEventListener('close', surFerme);
      actions.onclick = e => { const m = e.target.closest('m-bouton'); if (m) finir(m.dataset.r === 'oui'); };
      d.showModal();
      requestAnimationFrame(() => actions.querySelector(`m-bouton[data-r="${danger ? 'non' : 'oui'}"] button`)?.focus());
    });
  }
}

/* ---------- Toasts : une zone d'annonce posée une fois (role=status ; role=alert pour une erreur), des messages qui partent seuls.
   annoncer(texte, { ton, duree, titre }) ; l'erreur reste jusqu'à ce qu'on la ferme. ---------- */
class MToast extends Base {
  construire() {
    const z = document.createElement('div'); z.className = 'm-toasts'; z.setAttribute('role', 'status'); z.setAttribute('aria-live', 'polite');
    const zA = document.createElement('div'); zA.className = 'm-toasts'; zA.setAttribute('role', 'alert'); zA.style.bottom = 'auto'; zA.style.top = '16px';
    this.append(z, zA); this._z = z; this._zA = zA;
  }
  annoncer(texte, { ton = 'info', duree = 5000, titre } = {}) {
    if (!this._z) this.connectedCallback();
    const a = document.createElement('m-alerte'); a.setAttribute('ton', ton); a.setAttribute('variante', 'contour'); a.setAttribute('fermable', '');
    if (titre) a.setAttribute('titre', titre); a.textContent = texte;
    (ton === 'erreur' ? this._zA : this._z).append(a);
    a.querySelector('[role]')?.removeAttribute('role'); // la zone parle déjà : pas d'annonce en double
    if (ton !== 'erreur' && duree > 0) setTimeout(() => a.remove(), duree);
    return a;
  }
}

/* ---------- Avatar : initiales sur un anneau de la palette catégorielle (jamais la couleur seule : le nom est dit). ---------- */
const initiales = nom => String(nom || '?').trim().split(/[\s-]+/).filter(Boolean).slice(0, 2).map(m => m[0].toUpperCase()).join('') || '?';
const teinteDe = nom => { let h = 0; for (const c of String(nom)) h = (h * 31 + c.codePointAt(0)) >>> 0; return `var(--m-cat-${(h % 6) + 1})`; };
function htmlAvatar(nom, couleur, cache) {
  const c = couleurSure(couleur) || teinteDe(nom);
  return `<span class="m-avatar" style="--a:${c}"${cache ? ' aria-hidden="true"' : ` role="img" aria-label="${esc(nom)}"`} title="${esc(nom)}">${esc(initiales(nom))}</span>`;
}
class MAvatar extends Base {
  construire() { this.innerHTML = htmlAvatar(this.getAttribute('nom'), this.getAttribute('couleur'), false); }
}
class MAvatars extends Base {
  static observedAttributes = ['noms', 'max'];
  construire() { this.maj(); }
  attributeChangedCallback() { if (this._fait) this.maj(); }
  maj() {
    let noms = []; const brut = this.getAttribute('noms') || '';
    try { noms = JSON.parse(brut); } catch (e) { noms = brut.split(',').map(s => s.trim()).filter(Boolean); }
    if (!Array.isArray(noms)) noms = [];
    const max = Math.max(1, +this.getAttribute('max') || 3), vus = noms.slice(0, noms.length > max ? max - 1 : max), reste = noms.length - vus.length;
    const dit = noms.length ? `${noms.length === 1 ? '1 personne' : noms.length + ' personnes'} : ${noms.join(', ')}` : 'Personne';
    this.innerHTML = `<span class="m-avatars" role="img" aria-label="${esc(dit)}" title="${esc(noms.join(', '))}">${vus.map(n => htmlAvatar(n, null, true)).join('')}${reste > 0 ? `<span class="m-plus" aria-hidden="true">+${reste}</span>` : ''}</span>`;
  }
}

/* ---------- Segment : 2 à 5 choix courts, tous visibles (motif radiogroup : ← → changent et choisissent). options = JSON
   [[valeur, libellé], …] ou « a, b, c ». Événement « change » : { valeur } ; propriété valeur. ---------- */
class MSegment extends Base {
  construire() {
    let opts = []; const brut = this.getAttribute('options') || '';
    try { opts = JSON.parse(brut); } catch (e) { opts = brut.split(',').map(s => s.trim()).filter(Boolean); }
    opts = opts.map(o => Array.isArray(o) ? o : [o, o]);
    const g = document.createElement('div'); g.className = 'm-segment'; g.setAttribute('role', 'radiogroup');
    g.setAttribute('aria-label', this.getAttribute('libelle') || 'Choix');
    g.innerHTML = opts.map(([v, l]) => `<button type="button" role="radio" data-valeur="${esc(v)}">${esc(l)}</button>`).join('');
    this.append(g); this._g = g;
    const bs = () => [...g.querySelectorAll('[role=radio]')];
    this._poser = (v, focus, emettre) => {
      bs().forEach(b => { const on = b.dataset.valeur === String(v); b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; if (on && focus) b.focus(); });
      this.setAttribute('valeur', v);
      if (emettre) this.dispatchEvent(new CustomEvent('change', { bubbles: true, detail: { valeur: v } }));
    };
    g.addEventListener('click', e => { const b = e.target.closest('[role=radio]'); if (b) this._poser(b.dataset.valeur, false, true); });
    g.addEventListener('keydown', e => {
      const l = bs(), i = l.findIndex(b => b.getAttribute('aria-checked') === 'true');
      const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]; if (!d) return;
      e.preventDefault(); this._poser(l[(i + d + l.length) % l.length].dataset.valeur, true, true);
    });
    this._poser(this.getAttribute('valeur') ?? (opts[0] || [''])[0], false, false);
  }
  get valeur() { return this.getAttribute('valeur'); }
  set valeur(v) { this._poser ? this._poser(v, false, false) : this.setAttribute('valeur', v); }
}

const ELEMENTS = { 'm-bouton': MBouton, 'm-champ': MChamp, 'm-case': MCase, 'm-bascule': MBascule, 'm-badge': MBadge, 'm-alerte': MAlerte, 'm-carte': MCarte,
  'm-chiffre': MChiffre, 'm-onglets': MOnglets, 'm-onglet': MOnglet, 'm-accordeon': MAccordeon, 'm-etapes': MEtapes, 'm-chargement': MChargement, 'm-vide': MVide,
  'm-entete': MEntete, 'm-legende': MLegende, 'm-menu': MMenu, 'm-dialogue': MDialogue, 'm-toast': MToast, 'm-avatar': MAvatar, 'm-avatars': MAvatars,
  'm-segment': MSegment };
export function definir(reg = customElements) { for (const [k, v] of Object.entries(ELEMENTS)) if (!reg.get(k)) reg.define(k, v); }

// Pont thème → variables --kit-* : le seul contrat entre un thème et les composants.
/**
 * Variables d'un thème, sous les noms du contrat kit-theme/0.1 (26 variables, liste fermée) et de la forme du kit
 * (kit.css : --rayon-*, --ff-*, --cible-*). Ce qui n'est pas au contrat garde un nom à part : --kit-ton-* (tons du thème),
 * --ff-titre et --ff-code (polices), --marque-* (logo) ; un consommateur du contrat les ignore sans erreur.
 */
export const CONTRAT_KIT = ['fond', 'surface', 'surface-2', 'texte', 'texte-2', 'bord', 'bord-champ', 'accent', 'accent-texte', 'accent-fond',
  'action', 'action-texte', 'action-survol', 'action-actif', 'focus', 'ok', 'ok-fond', 'attention', 'attention-fond', 'attention-filet',
  'alerte', 'alerte-fond', 'info', 'info-fond', 'papier', 'ombre'];
export function valeursContrat(t, mode = 'clair') {
  return {
    fond: t.fond, surface: t.surface, 'surface-2': t.douce, texte: t.encre, 'texte-2': t.second, bord: t.ligne, 'bord-champ': t.ligneForte,
    accent: t.accentTexte, 'accent-texte': t.surAccent, 'accent-fond': t.accentDoux,
    action: t.accent, 'action-texte': t.surAccent, 'action-survol': t.accentSurvol, 'action-actif': t.accentActif || t.accentSurvol,
    focus: t.focus, ok: t.succes, 'ok-fond': t.succesDoux, attention: t.attention, 'attention-fond': t.attentionDoux, 'attention-filet': t.attention,
    alerte: t.erreur, 'alerte-fond': t.erreurDoux, info: t.info, 'info-fond': t.infoDoux,
    papier: '#FFFFFF', ombre: mode === 'sombre' ? 'rgba(0, 0, 0, 0.6)' : 'rgba(0, 0, 0, 0.35)',
  };
}
export function jetonsKit(t, polices, rayons, extra = {}, mode = 'clair') {
  const c = valeursContrat(t, mode);
  const v = {
    ...Object.fromEntries(CONTRAT_KIT.map((k) => ['--kit-' + k, c[k]])),
    '--rayon-petit': rayons[0] + 'px', '--rayon-moyen': rayons[1] + 'px', '--rayon-grand': rayons[2] + 'px', '--rayon-pastille': '999px',
    '--cible-bureau': '44px', '--ff-texte': polices.texte, '--ff-chiffres': polices.texte, '--ff-titre': polices.titre, '--ff-code': polices.code,
    ...Object.fromEntries(Object.entries(t.tons || {}).flatMap(([k, x]) => [[`--kit-ton-${k}-doux`, x.doux], [`--kit-ton-${k}-fort`, x.fort], [`--kit-ton-${k}-plein`, x.plein], [`--kit-ton-${k}-sur`, x.surPlein]])),
    ...extra,
  };
  return Object.entries(v).filter(([, x]) => x).map(([k, x]) => `${k}:${x}`).join(';');
}
export const NOMS_ELEMENTS = Object.keys(ELEMENTS);
/** Pour les composants de vue : les mêmes règles d'échappement, de couleur et d'avatar, sans les recopier. */
export const aides = { esc, couleurSure, initiales, teinteDe, htmlAvatar, uid };
/** Une confirmation sans poser d'élément soi-même : un seul <m-dialogue> par document. */
export function confirmer(opts, doc = document) {
  let d = doc.querySelector('m-dialogue'); if (!d) { d = doc.createElement('m-dialogue'); doc.body.append(d); }
  return d.demander(opts);
}
/** Un message bref, sans poser d'élément soi-même : un seul <m-toast> par document. */
export function annoncer(texte, opts, doc = document) {
  let z = doc.querySelector('m-toast'); if (!z) { z = doc.createElement('m-toast'); doc.body.append(z); }
  return z.annoncer(texte, opts);
}

/**
 * La fiche de chaque composant de base, tenue À CÔTÉ de son code : une page de référence peut la lire telle quelle.
 * Changer un composant sans changer sa fiche est une faute de relecture.
 */
export const DOC = {
  'm-bouton': { role: 'Action. Variantes principal, secondaire, discret, danger ; taille petit.', attributs: 'variante, taille, chargement, desactive, type', evenements: 'click (bouton natif)', a11y: 'bouton natif ; aria-busy pendant le chargement' },
  'm-champ': { role: 'Champ libellé simple (texte, nombre, liste, zone).', attributs: 'libelle, type, aide, erreur, requis, valeur, indice, desactive, libelle-masque', evenements: 'input, change (natifs)', a11y: 'label relié, aide et erreur en aria-describedby' },
  'm-case': { role: 'Case à cocher (accord, option).', attributs: 'libelle, coche, desactive', evenements: 'change', a11y: 'case native' },
  'm-bascule': { role: 'Réglage qui prend effet tout de suite.', attributs: 'libelle, active', evenements: 'change { active }', a11y: 'role=switch, Espace et Entrée' },
  'm-badge': { role: 'Étiquette courte : statut, compte, état.', attributs: 'ton, variante (contour, plein), icone', evenements: '—', a11y: 'texte toujours présent ; icône pour les tons d’état' },
  'm-alerte': { role: 'Message : information, réussite, attention, erreur…', attributs: 'ton, titre, variante (contour, plein, bandeau), fermable', evenements: '—', a11y: 'role=alert pour l’erreur, status sinon ; libellé du ton lu' },
  'm-carte': { role: 'Bloc d’information, cliquable en entier si lien.', attributs: 'titre, lien, repere (couleur de bordure), riche (contenu en bloc)', evenements: '—', a11y: 'un seul arrêt de tabulation (le titre)' },
  'm-chiffre': { role: 'Indicateur chiffré.', attributs: 'valeur, libelle, evolution', evenements: '—', a11y: 'sens de l’évolution dit en mots' },
  'm-onglets': { role: 'Onglets (avec m-onglet libelle=…).', attributs: 'libelle', evenements: '—', a11y: 'motif tabs : ← → Début Fin' },
  'm-accordeon': { role: 'Section repliable.', attributs: 'libelle, ouvert', evenements: 'toggle (natif)', a11y: 'details/summary natifs' },
  'm-etapes': { role: 'Suite d’étapes (ol, li data-etat=fait|encours|avenir).', attributs: '—', evenements: '—', a11y: 'aria-current=step ; état lu' },
  'm-chargement': { role: 'Attente.', attributs: 'libelle', evenements: '—', a11y: 'role=status' },
  'm-vide': { role: 'État vide, avec ce qu’on peut faire.', attributs: 'titre', evenements: '—', a11y: '—' },
  'm-entete': { role: 'En-tête de marque (carré, coin de la couleur du service).', attributs: 'nom', evenements: '—', a11y: 'logo décoratif' },
  'm-legende': { role: 'Légende de couleurs (span data-couleur).', attributs: 'libelle', evenements: '—', a11y: 'role=list ; le nom accompagne la couleur' },
  'm-menu': { role: 'Menu d’actions ou d’affichage (m-item, m-sep, m-titre).', attributs: 'libelle, icone, aligne=droite, variante, taille ; m-item : valeur, case, groupe, coche, danger, desactive', evenements: 'choix { valeur, coche }', a11y: 'motif menu button : Entrée/↓ ouvrent, ↑ ↓ Début Fin lettre, Échap rend le focus' },
  'm-dialogue': { role: 'Confirmation (remplace confirm()).', attributs: '— ; méthode demander({ titre, texte, confirmer, annuler, danger }) → Promise<boolean> ; aide confirmer()', evenements: '—', a11y: '<dialog> modal natif ; focus sur « Annuler » si destructeur' },
  'm-toast': { role: 'Messages brefs.', attributs: '— ; méthode annoncer(texte, { ton, duree, titre }) ; aide annoncer()', evenements: '—', a11y: 'zone status (alert pour l’erreur), pas d’annonce en double' },
  'm-avatar': { role: 'Une personne.', attributs: 'nom, couleur', evenements: '—', a11y: 'role=img, nom lu' },
  'm-avatars': { role: 'Plusieurs personnes (+N au-delà de max).', attributs: 'noms (JSON ou liste), max', evenements: '—', a11y: '« 4 personnes : … » lu' },
  'm-segment': { role: '2 à 5 choix courts tous visibles (vue, densité).', attributs: 'libelle, options (JSON ou liste), valeur', evenements: 'change { valeur }', a11y: 'radiogroup : ← → changent' },
};
