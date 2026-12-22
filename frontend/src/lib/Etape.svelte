<script>
  // Une étape ouverte : sa galerie, puis une photo en grand (flèches, touches, glissement du doigt).
  import ChevronLeft from '@lucide/svelte/icons/chevron-left'
  import ChevronRight from '@lucide/svelte/icons/chevron-right'
  import Play from '@lucide/svelte/icons/play'
  import Pencil from '@lucide/svelte/icons/pencil'
  import Star from '@lucide/svelte/icons/star'
  import Album from './Album.svelte'
  import Croix from './Croix.svelte'
  import { Button } from '$lib/components/ui/button/index.js'
  import BoutonMaintenu from '$lib/components/BoutonMaintenu.svelte'
  import { api } from './api.js'
  import { ageDit, periode, quandDit, foisDit } from '$lib/dates.js'

  let { etape, nouvelles = new Set(), immich = '', portImmich = 0, onferme, oncorrige } = $props()
  let album = $state(null)   // 0.12 : la photo dont on ouvre l'album
  // Immich dans le navigateur : l'adresse réglée, sinon le même hôte que Sillage sur le port d'Immich (en http).
  // Ce lien fait partie des gestes de correction : il est pour le propriétaire, pas pour une future vue d'invité.
  const adresseImmich = $derived(immich || (portImmich && location.protocol === 'http:' ? `http://${location.hostname}:${portImmich}` : ''))
  let corrige = $state(false)   // les gestes de correction sont rangés : on les sort par le crayon
  let nom = $state('')
  const ids = $derived(etape.photos.map((p) => p.id))

  function ouvrirCorrection() { corrige = !corrige; nom = etape.nom }
  const nomChange = $derived(!!nom.trim() && nom.trim() !== etape.nom)
  function nommer(e) {
    e.preventDefault()
    if (nomChange) oncorrige?.({ sorte: 'titre', effacer: ids, poser: etape.phare, valeur: nom.trim() })
  }
  // Une photo retirée fait reculer le curseur s'il était sur la dernière
  async function retirer(sorte) {
    const p = etape.photos[grande]
    if (etape.photos.length === 1) { grande = null; await oncorrige?.({ sorte, poser: p.id }); onferme?.(); return }
    await oncorrige?.({ sorte, poser: p.id })
    grande = Math.min(grande, etape.photos.length - 1)
  }
  let grande = $state(null) // rang de la photo ouverte en grand
  let boite
  let depart = 0

  const titre = $derived(etape.nom || quandDit(etape))
  const aller = (pas) => { grande = (grande + pas + etape.photos.length) % etape.photos.length }

  function touche(e) {
    if (album) return                    // 0.12 : l'album ouvert garde les touches pour lui
    if (e.key === 'Escape') { e.preventDefault(); grande === null ? onferme?.() : (grande = null) }
    else if (grande !== null && e.key === 'ArrowRight') aller(1)
    else if (grande !== null && e.key === 'ArrowLeft') aller(-1)
  }
  $effect(() => { boite?.showModal(); document.documentElement.style.overflow = 'hidden'; return () => (document.documentElement.style.overflow = '') })
</script>

<svelte:window onkeydown={touche} />

<dialog bind:this={boite} class="etape-ouverte" aria-label={titre} oncancel={(e) => e.preventDefault()}>
  <header>
    <div class="min-w-0">
      <h2 class={etape.nom ? 'plume text-affiche text-balance' : 'text-intertitre font-semibold text-balance'}>{titre}</h2>
      {#if etape.sejour}<span class="sejour">Séjour</span>{/if}
      <p class="text-secondaire text-muted-foreground">{etape.nom ? quandDit(etape) + foisDit(etape) + ' · ' : ''}{ageDit(etape.age, etape.vers)}{etape.age != null ? ' · ' : ''}{etape.photos.length} photo{etape.photos.length > 1 ? 's' : ''}</p>
    </div>
    <div class="flex flex-none gap-2">
      <Button variant="outline" size="icon" class="rond" aria-label="Corriger l'étape" aria-pressed={corrige} onclick={ouvrirCorrection}><Pencil class="size-5" aria-hidden="true" /></Button>
      {#if grande === null}<Croix label="Fermer l'étape" onclick={() => onferme?.()} />{/if}
    </div>
  </header>
  {#if corrige}
    <form class="correction" aria-label="Corriger l'étape" onsubmit={nommer}>
      <label for="nom-etape">Nom de l'étape</label>
      <div class="ligne">
        <input id="nom-etape" bind:value={nom} placeholder="Par exemple : Mariage de…" maxlength="200" />
        <Button type="submit" attente={!nomChange}>Nommer</Button>
        {#if etape.nom_choisi}<BoutonMaintenu nom="Rendre le nom d'origine" forme="bouton" onconfirme={async () => { await oncorrige?.({ sorte: 'titre', effacer: ids }); nom = etape.nom }} />{/if}
      </div>
      <div class="ligne">
        {#if etape.masquee}
          <Button variant="outline" onclick={() => oncorrige?.({ sorte: 'masquee', effacer: ids })}>Remettre l'étape dans le chemin</Button>
        {:else}
          <Button variant="outline" onclick={() => oncorrige?.({ sorte: 'masquee', effacer: ids, poser: etape.phare })}>Masquer cette étape</Button>
        {/if}
        {#if etape.sejour}
          <Button variant="outline" onclick={() => oncorrige?.({ sorte: 'hors_temps_forts', sejour: etape.sejour, retirer: !etape.hors_temps_forts })}>
            {etape.hors_temps_forts ? 'Remettre dans les temps forts' : 'Retirer des temps forts'}
          </Button>
        {/if}
        <span class="aide">Pour une photo : ouvre-la, les gestes sont en bas.</span>
      </div>
    </form>
  {/if}
  <ul class="galerie" aria-label="Photos de l'étape">
    {#each etape.photos as p, i (p.id)}
      <li>
        <Button variant="ghost" class="vignette" onclick={() => (grande = i)} aria-label={'Photo ' + (i + 1) + (p.video ? ' (vidéo)' : '')}>
          <img src={'/api/vignette/' + p.id} alt="" loading="lazy" />
          {#if p.id === etape.phare}<span class="phare" title="Photo phare"><Star class="size-3.5" aria-label="Photo phare" /></span>{/if}
          {#if p.video}<span class="video"><Play class="size-4" aria-hidden="true" /></span>{/if}
          {#if nouvelles.has(p.id)}<span class="neuve">Nouvelle</span>{/if}
        </Button>
      </li>
    {/each}
  </ul>

  {#if grande !== null}
    {@const p = etape.photos[grande]}
    <div class="plein" role="group" aria-label={'Photo ' + (grande + 1) + ' sur ' + etape.photos.length}
         ontouchstart={(e) => (depart = e.touches[0].clientX)}
         ontouchend={(e) => { const d = e.changedTouches[0].clientX - depart; if (Math.abs(d) > 50) aller(d < 0 ? 1 : -1) }}>
      {#key p.id}
        {#if p.video}
          <!-- 0.10 : la vidéo se lit ici (lue par morceaux dans Immich) -->
          <video src={'/api/video/' + p.id} poster={'/api/vignette/' + p.id + '?grande=true'} controls playsinline preload="metadata"></video>
        {:else}
          <img src={'/api/vignette/' + p.id + '?grande=true'} alt="" />
        {/if}
      {/key}
      {#if !album}<Croix label="Fermer la photo" onclick={() => (grande = null)} />{/if}
      {#if etape.photos.length > 1}
        <Button variant="outline" size="icon" class="rond avant" aria-label="Photo précédente" onclick={() => aller(-1)}><ChevronLeft class="size-6" aria-hidden="true" /></Button>
        <Button variant="outline" size="icon" class="rond apres" aria-label="Photo suivante" onclick={() => aller(1)}><ChevronRight class="size-6" aria-hidden="true" /></Button>
      {/if}
      {#if oncorrige}
        <div class="gestes" role="group" aria-label="Corriger cette photo">
          <Button variant="outline" disabled={p.id === etape.phare} onclick={() => oncorrige({ sorte: 'phare', effacer: ids, poser: p.id })}>{p.id === etape.phare ? 'Photo phare' : 'En faire la photo phare'}</Button>
          <BoutonMaintenu nom="Retirer du chemin" forme="bouton" onconfirme={() => retirer('retiree')} />
          <BoutonMaintenu nom="Ce n'est pas cette personne" forme="bouton" onconfirme={() => retirer('pas_elle')} />
          <!-- Une photo qui vient d'Immich s'ouvre dans Immich, dans un autre onglet (décision du 20/12/2026) -->
          {#if adresseImmich}<Button variant="outline" href={adresseImmich + '/photos/' + p.id} target="_blank" rel="noopener noreferrer">Ouvrir dans Immich</Button>{/if}
        </div>
      {/if}
      {#if !album}<Button variant="outline" class="face-croix" onclick={() => (album = p.id)}>Voir tout l'album</Button>{/if}
      <p class="pied">{grande + 1} / {etape.photos.length}{p.video ? ' · vidéo' : ''}</p>
    </div>
  {/if}
  {#if album}
    <Album charger={() => api.get('/api/album/' + album)} image={(id, g) => '/api/vignette/' + id + (g ? '?grande=true' : '')}
           video={(id) => '/api/video/' + id} onferme={() => (album = null)} />
  {/if}
</dialog>

<style>
  .sejour { display: inline-block; padding: 0 0.5rem; border-radius: 999px; font-size: var(--text-petit); font-weight: 600; border: 1px solid var(--app); color: var(--app-texte); }
  .neuve { position: absolute; left: 0.25rem; bottom: 0.25rem; padding: 0 0.5rem; border-radius: 999px; font-size: var(--text-petit); font-weight: 600; background: var(--app); color: var(--app-contraste); }
  .etape-ouverte { width: min(64rem, 100%); max-width: 100%; height: 100dvh; max-height: 100dvh; margin: 0 auto; padding: 0; border: 0; background: var(--background); color: var(--foreground); overflow-y: auto; }
  .etape-ouverte::backdrop { background: rgb(0 0 0 / 0.7); }
  header { position: sticky; top: 0; z-index: 2; display: flex; align-items: flex-start; justify-content: space-between; gap: 1rem;
           padding: calc(1rem + env(safe-area-inset-top, 0px)) calc(4rem + env(safe-area-inset-right, 0px)) 0.75rem max(1rem, env(safe-area-inset-left, 0px)); background: var(--background); border-bottom: 1px solid var(--border); }
  /* Les boutons ronds sont des Button du socle : leur style passe par :global (le bouton est dessiné par le composant) */
  .etape-ouverte :global(.rond) { flex: none; border-radius: 50%; }
  .galerie { list-style: none; margin: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(7.5rem, 1fr)); gap: 0.5rem;
             padding: 1rem max(1rem, env(safe-area-inset-right, 0px)) calc(1.5rem + env(safe-area-inset-bottom, 0px)) max(1rem, env(safe-area-inset-left, 0px)); }
  .galerie :global(.vignette) { position: relative; display: block; width: 100%; height: auto; padding: 0; overflow: hidden; border-color: transparent; border-radius: 0.5rem; }
  .galerie :global(.vignette img) { width: 100%; aspect-ratio: 1; object-fit: cover; background: var(--secondary); transition: transform 0.2s; }
  .galerie :global(.vignette:hover img) { transform: scale(1.04); }
  .video { position: absolute; right: 0.25rem; bottom: 0.25rem; display: grid; place-items: center; width: 1.75rem; height: 1.75rem; border-radius: 50%; background: rgb(0 0 0 / 0.6); color: #fff; }
  .plein { position: fixed; inset: 0; z-index: 10; display: grid; place-items: center; background: #0b0a09; }
  .plein img, .plein video { max-width: 100%; max-height: 100dvh; object-fit: contain; }
  .plein video { z-index: 1; max-height: calc(100dvh - 9rem); }
  .plein :global(.rond) { z-index: 2; position: absolute; background: rgb(0 0 0 / 0.55); color: #fff; border-color: rgb(255 255 255 / 0.2); }
  .plein :global(.avant) { left: max(0.75rem, env(safe-area-inset-left, 0px)); top: 50%; margin-top: -1.375rem; }
  .plein :global(.apres) { right: max(0.75rem, env(safe-area-inset-right, 0px)); top: 50%; margin-top: -1.375rem; }
  /* Le compteur passe sous les boutons et ne prend pas les clics : il recouvrait la croix. */
  .pied { pointer-events: none; z-index: 0; position: absolute; top: calc(1.4rem + env(safe-area-inset-top, 0px)); left: 0; right: 0; margin: 0; text-align: center; font-size: var(--text-secondaire); color: #d8d2c8; text-shadow: 0 1px 3px #000; }
  .correction { display: grid; gap: 0.5rem; padding: 0.75rem max(1rem, env(safe-area-inset-right, 0px)) 1rem max(1rem, env(safe-area-inset-left, 0px)); border-bottom: 1px solid var(--border); background: var(--card); }
  .correction label { font-size: var(--text-petit); letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-foreground); }
  .ligne { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; }
  .ligne input { flex: 1 1 14rem; min-width: 0; height: var(--hauteur-bouton); padding: 0 0.75rem; font-size: var(--text-courant); border: 1px solid var(--input); border-radius: 0.5rem; background: transparent; color: inherit; }
  .aide { font-size: var(--text-secondaire); color: var(--muted-foreground); }
  .phare { position: absolute; left: 0.25rem; top: 0.25rem; display: grid; place-items: center; width: 1.5rem; height: 1.5rem; border-radius: 50%; background: var(--app); color: var(--app-contraste); }
  .gestes { position: absolute; left: 0; right: 0; bottom: calc(0.75rem + env(safe-area-inset-bottom, 0px)); z-index: 2; display: flex; flex-wrap: wrap; justify-content: center; gap: 0.5rem; padding: 0 0.75rem; }
</style>
