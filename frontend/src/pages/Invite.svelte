<script>
  import Repliable from '$lib/components/Repliable.svelte'
  // 0.5 : le chemin montré à un invité des chambres, ouvert par l'adresse à jeton que Home Assistant a demandée.
  // Ni mot de passe, ni corrections, ni lien vers Immich : la photo phare de chaque étape, et rien d'autre.
  // Deux invités : leur chemin commun (par décennie) ; sans photo ensemble, le chemin de chacun.
  // 0.17 : sous chaque photo, « Pas la bonne année ? » (avis transmis au propriétaire, jamais écrit dans Immich) ;
  // en bas, « Aidez-moi à dater » : des photos des invités qui attendent leur année. Les photos sont nommées par
  // un identifiant propre à Sillage, jamais par celui d'Immich.
  import { onMount, tick } from 'svelte'
  import { ageDit, periode, quandDit, foisDit } from '$lib/dates.js'
  import Album from '$lib/Album.svelte'
  import Croix from '$lib/Croix.svelte'
  import Signaler from '$lib/Signaler.svelte'
  import Arbre from '$lib/Arbre.svelte'

  // apercu (0.6) : la même page, montrée au propriétaire dans l'onglet « Chambres »
  let { jeton, apercu = false } = $props()
  let d = $state(null)
  let erreur = $state('')
  let tout = $state(false)
  let rang = $state(0)
  let grande = $state(null) // 0.8 : l'étape dont la photo phare est ouverte en grand
  let album = $state(null)  // 0.12 : la photo phare dont on regarde l'album
  let avis = $state({})     // 0.17 : identifiant de photo → avis de l'invité ({ etat: 'signale' | 'regardee', … })
  let redatees = $state(0)  // 0.17 : avis de cette invitation acceptés ou corrigés par le propriétaire
  let zoom = $state(null)   // 0.17 : la photo de « Aidez-moi à dater » ouverte en grand
  // 0.22 : l'arbre de famille des invités (masqué côté serveur) ; pas de bouton s'ils ne sont pas dans l'arbre
  let arbre = $state(null)
  let restantes = $state(0)
  let arbreOuvert = $state(false)
  // 0.26 : « Du nouveau depuis votre dernier séjour » : toucher une ligne descend jusqu'à l'étape dans la frise
  const finDit = (j) => new Date(j + 'T00:00:00').toLocaleDateString('fr-FR', { day: 'numeric', month: 'long', year: 'numeric' })
  const ligneNeuf = (e) => (e.nouvelle ? 'Nouveau : ' : '+' + e.photos + ' photo' + (e.photos > 1 ? 's' : '') + ' · ')
    + (e.nom ? e.nom + ', ' : '') + e.debut.slice(0, 4) + (e.nouvelle ? ' (' + e.photos + ' photo' + (e.photos > 1 ? 's' : '') + ')' : '')
  async function allerA(cle) {
    const i = chemins.findIndex((c) => c.chapitres.some((ch) => ch.etapes.some((x) => x.cle === cle)))
    if (i >= 0) rang = i
    tout = true
    choisis = []
    await tick()
    document.getElementById('etape-' + cle)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
  const prendreAvis = (j) => { if (j) { avis = j.signalements || {}; redatees = j.photos_redatees || 0 } }
  const merci = (n) => n === 1 ? 'Grâce à vous, 1 photo a retrouvé son année.' : `Grâce à vous, ${n} photos ont retrouvé leur année.`
  // 0.11 : plusieurs invités : un clic sur un prénom ou sur « Ensemble » ne garde que ces étapes (plusieurs à la fois) ; rien de choisi = tout
  let choisis = $state([])
  const basculer = (k) => (choisis = choisis.includes(k) ? choisis.filter((x) => x !== k) : [...choisis, k])

  // 0.28 : à plusieurs, « Ensemble » d'abord, puis le chemin de chacun (un onglet par prénom)
  const chemins = $derived(d ? (d.commun ? [{ ...d.commun, onglet: 'Ensemble' }, ...d.chacun] : d.chacun) : [])
  const vu = $derived(chemins[Math.min(rang, chemins.length - 1)] || null)
  const forts = $derived(vu ? vu.chapitres.reduce((n, c) => n + c.etapes.filter((e) => e.temps_fort).length, 0) : 0)
  const chapitres = $derived.by(() => {
    if (!vu) return []
    let i = 0
    return vu.chapitres
      .map((c) => ({ ...c, etapes: c.etapes.filter((e) => (tout || !forts || e.temps_fort) && (!choisis.length || choisis.includes(e.qui ?? 'ensemble'))).map((e) => ({ ...e, cote: i++ % 2 ? 'droite' : 'gauche' })) }))
      .filter((c) => c.etapes.length)
  })
  // 0.7 : la frise de plusieurs invités, une couleur par invité et celle de Sillage (lavande depuis la 0.10.1) pour les moments ensemble
  const COULEURS = ['#7fb7e6', '#e58fa8', '#8fd1a6', '#e3b556']   // le 4e était lavande : trop proche de « ensemble »
  const couleur = (qui) => (qui === 'ensemble' || qui == null ? 'var(--app)' : COULEURS[qui % COULEURS.length])
  const prenom = (nom) => nom.split(' ')[0]
  const prenoms = (noms) => noms.length < 2 ? noms.join('') : noms.slice(0, -1).join(', ') + ' et ' + noms.at(-1)

  // Le trait se remplit à mesure qu'on descend, les étapes apparaissent en entrant dans l'écran.
  let boite = $state(null)
  let avancee = $state(0)
  function mesurer() {
    if (!boite) return
    const r = boite.getBoundingClientRect()
    avancee = Math.max(0, Math.min(1, (innerHeight * 0.72 - r.top) / Math.max(r.height, 1)))
  }
  function apparait(noeud) {
    if (!('IntersectionObserver' in window) || matchMedia('(prefers-reduced-motion: reduce)').matches) { noeud.classList.add('vue'); return }
    const o = new IntersectionObserver((vus) => vus.forEach((v) => { if (v.isIntersecting) { v.target.classList.add('vue'); o.unobserve(v.target) } }), { rootMargin: '0px 0px -8% 0px' })
    o.observe(noeud)
    return { destroy: () => o.disconnect() }
  }
  $effect(() => { chapitres; requestAnimationFrame(mesurer) })

  onMount(async () => {
    try {
      const r = await fetch(`/api/invite/${encodeURIComponent(jeton)}`)
      if (!r.ok) throw new Error(r.status === 404 ? 'Cette page n\'est plus valable : le séjour est terminé, ou le lien a changé.' : 'Sillage ne répond pas pour l\'instant.')
      d = await r.json()
      prendreAvis(d)
    } catch (e) { erreur = e.message }
    try {
      const r = await fetch(`/api/invite/${encodeURIComponent(jeton)}/arbre`)
      if (r.ok) { const j = await r.json(); arbre = j.arbre; restantes = j.propositions_restantes || 0 }
    } catch { /* pas d'arbre : pas de bouton */ }
  })
</script>

<svelte:window onscroll={mesurer} onresize={mesurer} onkeydown={(ev) => { if (ev.key === 'Escape' && !album) { grande = null; zoom = null } }} />

{#snippet boutonArbre()}
  {#if arbre}
    <button type="button" class="bouton-arbre" onclick={() => (arbreOuvert = true)}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="5" r="2.2"/><circle cx="6" cy="19" r="2.2"/><circle cx="18" cy="19" r="2.2"/><path d="M12 7.2v4.3M12 11.5 6.8 16.9M12 11.5l5.2 5.4"/></svg>
      Votre arbre de famille
    </button>
  {/if}
{/snippet}

{#snippet aidezMoi()}
  {#if d?.aidez?.length}
    <section class="aidez" aria-labelledby="aidez-titre">
      <h2 id="aidez-titre">Aidez-moi à dater</h2>
      <p>Ces photos attendent encore leur année. Si un souvenir vous revient, dites-le à votre hôte.</p>
      <Repliable titre="Photos à dater" nombre={d.aidez.length}>
      <ul>
        {#each d.aidez as p (p.id)}
          <li class:signalee={avis[p.id]?.etat === 'signale'}>
            <button type="button" class="vignette" aria-label="Voir en grand" onclick={() => (zoom = p.id)}>
              <img src={`/api/invite/${encodeURIComponent(jeton)}/vignette/${p.id}?petite=true`} alt="" loading="lazy" />
            </button>
            <Signaler {jeton} photo={p.id} annee={null} avis={avis[p.id]} onavis={prendreAvis} lecture={apercu} libelle="Je connais l'année" />
          </li>
        {/each}
      </ul>
      </Repliable>
    </section>
  {/if}
{/snippet}

{#snippet sousAlbum(p)}
  <Signaler {jeton} photo={p.id} annee={p.annee} avis={avis[p.id]} onavis={prendreAvis} lecture={apercu} />
{/snippet}

<svelte:element this={apercu ? 'div' : 'main'} class={apercu ? '' : 'mx-auto max-w-5xl px-[max(1rem,env(safe-area-inset-left))] pt-[calc(1.25rem+env(safe-area-inset-top))] pb-[calc(2rem+env(safe-area-inset-bottom))]'}>
  {#if erreur}
    <div class="accueil" role="alert"><h1 class="plume">Sillage</h1><p>{erreur}</p></div>
  {:else if !d}
    <p class="text-secondaire text-muted-foreground" role="status">Un instant…</p>
  {:else if d.accueil}
    <div class="accueil">
      <h1 class="plume">Bienvenue{d.invites.length ? ' ' + prenoms(d.invites) : ''}</h1>
      <p>Pas encore de souvenirs ici : les photos du séjour viendront.</p>
      {@render boutonArbre()}
    </div>
    {#if redatees > 0}<p class="merci" role="status">{merci(redatees)}</p>{/if}
    {@render aidezMoi()}
  {:else}
    <header class="entete">
      <h1>{vu?.ensemble ? 'Votre chemin ensemble' : d.commun && vu ? `Le chemin de ${prenom(vu.nom)}` : chemins.length > 1 ? 'Vos chemins' : 'Votre chemin'}</h1>
      {#if vu.ensemble}
        <ul class="legende" aria-label="Montrer le chemin de">
          {#each vu.invites as n, i}
            <li style:--qui={couleur(i)}><button type="button" aria-pressed={choisis.includes(i)} onclick={() => basculer(i)}>{prenom(n)}</button></li>
          {/each}
          <li style:--qui={couleur('ensemble')}><button type="button" aria-pressed={choisis.includes('ensemble')} onclick={() => basculer('ensemble')}>Ensemble</button></li>
          {#if choisis.length}<li class="tous"><button type="button" onclick={() => (choisis = [])}>Tout montrer</button></li>{/if}
        </ul>
      {/if}
      {#if redatees > 0}<p class="merci" role="status">{merci(redatees)}</p>{/if}
      {@render boutonArbre()}
    </header>

    {#if d.nouveautes?.etapes?.length}
      <section class="neuf" aria-labelledby="titre-neuf">
        <h2 id="titre-neuf">Du nouveau depuis votre dernier séjour</h2>
        <p class="depuis">Photos arrivées depuis le {finDit(d.nouveautes.depuis)}.</p>
        <Repliable class="border-0 bg-transparent" titre="Étapes nouvelles" nombre={d.nouveautes.etapes.length}>
        <ul>
          {#each d.nouveautes.etapes as e (e.cle)}
            <li><button type="button" onclick={() => allerA(e.cle)}>
              <img src={`/api/invite/${encodeURIComponent(jeton)}/vignette/${e.phare}`} alt="" loading="lazy" />
              <span>{ligneNeuf(e)}</span>
            </button></li>
          {/each}
        </ul>
        </Repliable>
        {#if d.nouveautes.autres_etapes}<p class="depuis">Et {d.nouveautes.autres_photos} photo{d.nouveautes.autres_photos > 1 ? 's' : ''} de plus dans le chemin.</p>{/if}
      </section>
    {/if}

    {#if chemins.length > 1}
      <div class="onglets" role="group" aria-label="Chemin de">
        {#each chemins as c, i}<button type="button" aria-pressed={i === rang} onclick={() => { rang = i; choisis = [] }}>{c.onglet ?? prenom(c.nom)}</button>{/each}
      </div>
    {/if}
    {#if forts > 0 && forts < vu.etapes}
      <div class="onglets bascule" role="group" aria-label="Ce que le chemin montre">
        <button type="button" aria-pressed={!tout} onclick={() => (tout = false)}>Temps forts</button>
        <button type="button" aria-pressed={tout} onclick={() => (tout = true)}>Tout</button>
      </div>
    {/if}

    {#if choisis.length && !chapitres.length}
      <p class="vide" role="status">Rien ici pour ce choix{!tout && forts ? ' parmi les temps forts' : ''}.
        {#if !tout && forts}<button type="button" class="lien" onclick={() => (tout = true)}>Voir tout</button>{/if}</p>
    {/if}
    {#key (vu.onglet ?? '') + vu.nom}
      <div class="chemin" bind:this={boite} style:--avancee={avancee}>
        {#each chapitres as c (c.cle)}
          <section aria-label={c.titre}>
            <h2 class="chapitre"><span>{c.titre}</span></h2>
            <ol>
              {#each c.etapes as e (e.cle)}
                <li id={'etape-' + e.cle} class="etape {e.cote}" class:petite={e.nombre === 1 && !e.nom} class:colore={e.qui != null} style:--qui={couleur(e.qui)} use:apparait>
                  <span class="point" class:fort={e.temps_fort} class:vers={e.vers != null} aria-hidden="true"></span>
                  <div class="carte">
                    <button type="button" class="ouvrir" aria-label={'Voir en grand : ' + (e.nom || quandDit(e))} onclick={() => (grande = e)}>
                      <img src={`/api/invite/${encodeURIComponent(jeton)}/vignette/${e.phare}`} alt="" loading="lazy" />
                    </button>
                    <span class="dit">
                      {#if e.qui != null}<span class="qui">{e.qui === 'ensemble' ? 'Ensemble' : prenom(vu.invites[e.qui])}</span>{/if}
                      {#if e.sejour}<span class="sejour">Séjour</span>{/if}
                      <strong class:plume={!!e.nom}>{e.nom || quandDit(e)}</strong>
                      <small>{e.nom ? quandDit(e) + foisDit(e) : ''}{e.nom && e.age != null ? ' · ' : ''}{ageDit(e.age, e.vers)}{e.nombre > 1 ? (e.nom || e.age != null ? ' · ' : '') + e.nombre + ' photos' : ''}</small>
                    </span>
                    <div class="sig"><Signaler {jeton} photo={e.phare} annee={e.annee} avis={avis[e.phare]} onavis={prendreAvis} lecture={apercu} /></div>
                  </div>
                </li>
              {/each}
            </ol>
          </section>
        {/each}
      </div>
    {/key}
    {@render aidezMoi()}
  {/if}
</svelte:element>

{#if arbreOuvert && arbre}
  <Arbre {arbre} invite={{ jeton }} {apercu} {restantes} onfermer={() => (arbreOuvert = false)} />
{/if}

{#if zoom}
  <div class="grand" role="dialog" aria-modal="true" aria-label="Photo à dater">
    <button type="button" class="fond" aria-label="Fermer" onclick={() => (zoom = null)}></button>
    <figure><img src={`/api/invite/${encodeURIComponent(jeton)}/vignette/${zoom}`} alt="" /></figure>
    <Croix label="Fermer" onclick={() => (zoom = null)} />
  </div>
{/if}

{#if grande}
  <div class="grand" role="dialog" aria-modal="true" aria-label={grande.nom || quandDit(grande)}>
    <button type="button" class="fond" aria-label="Fermer" onclick={() => (grande = null)}></button>
    <figure>
      <img src={`/api/invite/${encodeURIComponent(jeton)}/vignette/${grande.phare}`} alt={grande.nom || ''} />
      <figcaption><strong class:plume={!!grande.nom}>{grande.nom || quandDit(grande)}</strong>{#if grande.nom}<small>{quandDit(grande)}</small>{/if}</figcaption>
    </figure>
    {#if !album}<Croix label="Fermer" onclick={() => (grande = null)} />
    <button type="button" class="face-croix" onclick={() => (album = grande.phare)}>Voir l'album</button>{/if}
  </div>
{/if}
{#if album}
  <Album charger={() => fetch(`/api/invite/${encodeURIComponent(jeton)}/album/${album}`).then((r) => { if (!r.ok) throw new Error('Album indisponible.'); return r.json() })}
         image={(id, g) => `/api/invite/${encodeURIComponent(jeton)}/vignette/${id}${g ? '' : '?petite=true'}`}
         secours={grande ? grande.nom || quandDit(grande) : ''} onferme={() => (album = null)}
         sous={sousAlbum} marque={(id) => avis[id]?.etat === 'signale'} />
{/if}

<style>
  .neuf { margin: 0 0 1.5rem; padding: 1rem 1.1rem; border: 1px solid var(--border); border-left: 4px solid var(--app); border-radius: 1rem; background: var(--card); }
  .neuf h2 { font-size: var(--text-courant); font-weight: 600; }
  .neuf .depuis { margin-top: 0.15rem; font-size: var(--text-secondaire); color: var(--muted-foreground); }
  .neuf ul { display: grid; gap: 0.5rem; margin-top: 0.7rem; }
  .neuf button { display: flex; gap: 0.7rem; align-items: center; width: 100%; text-align: left; font-size: var(--text-secondaire); }
  .neuf img { width: 3rem; height: 3rem; flex: none; border-radius: 0.6rem; object-fit: cover; background: var(--secondary); }
  .sejour { display: inline-block; width: fit-content; padding: 0 0.45rem; border-radius: 999px; font-size: var(--text-petit); font-weight: 600; border: 1px solid var(--app); color: var(--app); }
  .chemin { position: relative; --trait: 1.25rem; }
  .chemin::before { content: ""; position: absolute; top: 0; bottom: 0; left: var(--trait); width: 3px; margin-left: -1.5px; border-radius: 3px;
                    background: color-mix(in oklab, var(--app) 22%, transparent); }
  /* Le trait plein : il descend avec la lecture */
  .chemin::after { content: ""; position: absolute; top: 0; bottom: 0; left: var(--trait); width: 3px; margin-left: -1.5px; border-radius: 3px;
                   background: var(--app); transform-origin: top; transform: scaleY(var(--avancee, 1)); transition: transform 0.25s ease-out; }
  .etape { opacity: 0; translate: 0 14px; transition: opacity 0.45s ease, translate 0.45s cubic-bezier(0.2, 0.8, 0.2, 1); }
  .etape:global(.vue) { opacity: 1; translate: 0 0; }
  @media (prefers-reduced-motion: reduce) { .chemin::after { transition: none; transform: none; } .etape { opacity: 1; translate: 0 0; transition: none; } }
  ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 1rem; }
  section + section { margin-top: 2rem; }
  .chapitre { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 5; margin: 0 0 1rem; padding: 0.5rem 0 0.5rem calc(var(--trait) * 2 + 0.25rem); background: linear-gradient(var(--background) 70%, transparent); }
  .chapitre span { font-size: var(--text-titre); font-weight: 300; letter-spacing: -0.035em; line-height: 1; color: var(--app); }
  .etape { position: relative; padding-left: calc(var(--trait) * 2 + 0.25rem); min-width: 0; }
  .point { z-index: 1; position: absolute; left: var(--trait); top: 1.6rem; width: 0.7rem; height: 0.7rem; margin-left: -0.35rem; border-radius: 50%; background: var(--background); border: 2px solid var(--app); }
  .point { border-color: var(--qui, var(--app)); }
  .point.fort { background: var(--qui, var(--app)); border-color: var(--qui, var(--app)); width: 0.95rem; height: 0.95rem; margin-left: -0.475rem; }
  /* 0.14 : un scan daté par estimation : le point en pointillé */
  .point.vers { background: var(--background); border-style: dashed; }
  .carte { display: flex; flex-direction: column; width: 100%; max-width: 26rem; overflow: hidden; text-align: left; border: 1px solid var(--border); border-radius: 1.1rem; background: var(--card); transition: border-color 0.2s, transform 0.2s; }
  .ouvrir { display: block; width: 100%; padding: 0; border: 0; background: none; cursor: zoom-in; }
  .petite .ouvrir { width: 4rem; flex: none; }
  .ouvrir img { display: block; }
  .carte img { width: 100%; aspect-ratio: 4 / 3; object-fit: cover; background: var(--secondary); }
  .dit { display: grid; gap: 0.15rem; padding: 0.7rem 0.9rem 0.8rem; min-width: 0; }
  .dit strong { font-weight: 600; text-wrap: balance; }
  .dit strong:global(.plume) { font-size: var(--text-affiche); padding-top: 0.1rem; }
  .petite .dit strong:global(.plume) { font-size: var(--text-titre); }
  .dit small { font-size: var(--text-secondaire); color: var(--muted-foreground); }
  /* Une photo isolée, sans nom : une simple ligne sur le trait */
  .petite .carte { flex-direction: row; align-items: center; max-width: 22rem; border-radius: 0.9rem; }
  .petite .carte img { width: 4rem; flex: none; aspect-ratio: 1; }
  .petite .point { top: 1.65rem; }
  .petite .dit strong { font-weight: 500; }

  @media (min-width: 768px) {
    .chemin { --trait: 50%; }
    .chapitre { padding-left: 0; text-align: center; }
    .chapitre span { background: var(--background); padding: 0 0.75rem; }
    .etape { padding-left: 0; width: calc(50% - 2rem); }
    .etape.droite { margin-left: calc(50% + 2rem); }
    .etape.gauche .carte { margin-left: auto; }
    .etape.gauche .point { left: calc(100% + 2rem); }
    .etape.droite .point { left: -2rem; }
    ol { gap: 0; }
    .etape + .etape { margin-top: -2.5rem; }
    .etape.petite + .etape, .etape + .etape.petite { margin-top: 0.75rem; }
  }
  .onglets { display: flex; flex-wrap: wrap; gap: 0.4rem; margin-bottom: 1.25rem; }
  .onglets button { min-height: 2.75rem; padding: 0 1rem; border-radius: 999px; border: 1px solid var(--border); background: var(--card); font-size: var(--text-courant); }
  .onglets button[aria-pressed='true'] { background: var(--app); border-color: var(--app); color: var(--app-contraste); font-weight: 600; }
  /* 0.7 : une ligne, la légende, la bascule : la frise commence tout de suite (carte de chambre de 300 px) */
  .entete { display: grid; gap: 0.5rem; margin-bottom: 0.9rem; }
  .bouton-arbre { justify-self: start; display: inline-flex; align-items: center; gap: 0.5rem; min-height: 2.75rem; padding: 0 1.1rem;
                  border-radius: 999px; border: 1px solid var(--app); background: transparent; color: var(--foreground); font: inherit;
                  font-size: var(--text-courant); cursor: pointer; }
  .bouton-arbre:hover { background: color-mix(in oklab, var(--app) 18%, transparent); }
  .bouton-arbre svg { width: 1.15rem; height: 1.15rem; color: var(--app); }
  .accueil .bouton-arbre { justify-self: center; }
  .entete h1 { margin: 0; font-size: var(--text-secondaire); font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-foreground); }
  .legende { display: flex; flex-wrap: wrap; gap: 0.35rem 1rem; margin: 0; padding: 0; list-style: none; font-size: var(--text-secondaire); }
  .legende li { display: inline-flex; }
  .legende button { display: inline-flex; align-items: center; gap: 0.45rem; min-height: 2.5rem; padding: 0 0.85rem; border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--qui) 45%, transparent); background: transparent; color: inherit; font: inherit; cursor: pointer; }
  .legende button::before { content: ""; width: 0.75rem; height: 0.75rem; border-radius: 50%; background: var(--qui); }
  .legende button[aria-pressed='true'] { background: color-mix(in srgb, var(--qui) 22%, transparent); border-color: var(--qui); font-weight: 600; }
  .legende .tous button { border-color: transparent; text-decoration: underline; text-underline-offset: 3px; opacity: 0.8; }
  .legende .tous button::before { display: none; }
  .vide { margin: 1rem 0; opacity: 0.85; }
  .vide .lien { border: 0; background: none; color: inherit; text-decoration: underline; cursor: pointer; font: inherit; padding: 0 0.25rem; min-height: 2.5rem; }
  .bascule { margin-bottom: 0.9rem; }
  .bascule button { min-height: 2.25rem; font-size: var(--text-secondaire); }
  .colore .carte { border-left: 4px solid var(--qui); }
  .qui { font-size: var(--text-petit); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: var(--qui); }
  .grand { position: fixed; inset: 0; z-index: 50; display: grid; place-items: center; padding: calc(0.75rem + env(safe-area-inset-top)) 0.75rem calc(0.75rem + env(safe-area-inset-bottom)); }
  .grand .fond { position: absolute; inset: 0; border: 0; background: color-mix(in oklab, black 88%, transparent); cursor: zoom-out; }
  .grand figure { position: relative; margin: 0; display: grid; gap: 0.5rem; justify-items: center; max-width: 100%; max-height: 100%; pointer-events: none; }
  .grand figure { width: 100%; }
  .grand img { width: 100%; height: calc(100dvh - 7rem); object-fit: contain; }
  .grand figcaption { display: grid; justify-items: center; color: var(--foreground); text-align: center; }
  .grand figcaption .plume { font-size: var(--text-titre); color: var(--app); }
  .grand small { color: var(--muted-foreground); }
  /* 0.17 : « Pas la bonne année ? » sous la photo ; une photo isolée garde sa ligne, le bouton passe dessous */
  .sig { padding: 0 0.9rem 0.35rem; }
  .petite .carte { flex-wrap: wrap; }
  .petite .sig { flex-basis: 100%; padding-top: 0; }
  .merci { margin: 0.25rem 0 0; font-size: var(--text-secondaire); color: var(--valide, var(--app)); }
  .aidez { margin-top: 3rem; padding-top: 1.5rem; border-top: 1px solid var(--border); }
  .aidez h2 { margin: 0 0 0.35rem; font-size: var(--text-intertitre); font-weight: 400; letter-spacing: -0.01em; color: var(--app); }
  .aidez > p { margin: 0 0 1rem; max-width: 46ch; color: var(--muted-foreground); font-size: var(--text-secondaire); }
  .aidez ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 1rem 0.75rem; grid-template-columns: repeat(auto-fill, minmax(min(44vw, 11rem), 1fr)); }
  .aidez li { min-width: 0; }
  .aidez li:has(:global(form)) { grid-column: 1 / -1; }   /* le formulaire ouvert prend toute la ligne (iPhone : deux colonnes) */
  .aidez .vignette { display: block; width: 100%; padding: 0; border: 0; background: var(--secondary); border-radius: 0.6rem; overflow: hidden; cursor: zoom-in; }
  .aidez .vignette img { display: block; width: 100%; aspect-ratio: 1; object-fit: cover; }
  .aidez li.signalee .vignette { outline: 2px solid color-mix(in srgb, var(--app) 70%, transparent); outline-offset: 2px; }
  .accueil { min-height: 40dvh; display: grid; place-content: center; gap: 0.75rem; text-align: center; padding: 2rem 1rem; }
  .accueil h1 { font-size: var(--text-affiche); margin: 0; }
  .accueil p { margin: 0; max-width: 34ch; color: var(--muted-foreground); }
</style>
