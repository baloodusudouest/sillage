<script>
  import Croix from './Croix.svelte'
  // 0.12 : toutes les photos de l'album d'une photo, dans Sillage (propriétaire ou invité).
  // charger() → { nom, photos: [{ id, video }], total } ; image(id, grande) → adresse de la vignette.
  // video(id) → adresse de lecture (propriétaire seulement) ; sans elle, une vidéo s'affiche en image.
  // secours : le titre quand il n'y a pas d'album (l'invité voit alors les photos de l'étape)
  // 0.17 (invité) : sous(p) : un bloc sous la photo ouverte en grand (« Pas la bonne année ? ») ;
  // marque(id) : vrai si la photo porte un avis en attente (petite marque « signalé » dans la grille)
  let { charger, image, video = null, onferme, secours = '', sous = null, marque = null } = $props()
  let album = $state(null)
  let erreur = $state('')
  let vue = $state(null)       // index de la photo ouverte en grand dans l'album
  let depart = 0
  $effect(() => {
    charger().then((a) => (album = a), (x) => (erreur = x.message || 'Album illisible.'))
  })
  const aller = (pas) => (vue = (vue + pas + album.photos.length) % album.photos.length)
  function touche(ev) {
    // 0.17 : en tapant une année, les flèches restent dans le champ
    if (ev.key !== 'Escape' && ev.target?.closest?.('input, textarea, select')) return
    if (ev.key === 'Escape') { ev.stopPropagation(); vue !== null ? (vue = null) : onferme?.() }
    else if (vue !== null && ev.key === 'ArrowRight') aller(1)
    else if (vue !== null && ev.key === 'ArrowLeft') aller(-1)
  }
</script>

<svelte:window onkeydown={touche} />

<div class="album" role="dialog" aria-modal="true" aria-label={album?.nom ? 'Album ' + album.nom : secours || 'Album'}>
  <header>
    <div class="titre">
      <p class="sur">{album && !album.nom && secours ? 'Photos' : 'Album'}</p>
      <h2>{album ? album.nom || secours || 'Sans nom' : 'Lecture…'}</h2>
      {#if album}<p class="compte">{album.photos.length} photo{album.photos.length > 1 ? 's' : ''}{album.total > album.photos.length ? ` sur ${album.total}` : ''}</p>{/if}
    </div>
    {#if vue === null}<Croix label="Fermer l'album" onclick={() => onferme?.()} />{/if}
  </header>
  {#if erreur}<p class="vide" role="alert">{erreur}</p>
  {:else if album && !album.photos.length}<p class="vide">Cette photo n'est dans aucun album{album.nom ? ' où l\'on vous voit' : ''}.</p>
  {:else if album}
    <ul class="grille">
      {#each album.photos as p, i (p.id)}
        <li><button type="button" onclick={() => (vue = i)} aria-label={'Photo ' + (i + 1) + (p.video ? ' (vidéo)' : '')}>
          <img src={image(p.id, false)} alt="" loading="lazy" />{#if p.video}<span class="lecture" aria-hidden="true">▶</span>{/if}
          {#if marque?.(p.id)}<span class="signale">signalé</span>{/if}
        </button></li>
      {/each}
    </ul>
  {/if}

  {#if vue !== null && album}
    {@const p = album.photos[vue]}
    <div class="grand" role="group" aria-label={'Photo ' + (vue + 1) + ' sur ' + album.photos.length}
         ontouchstart={(e) => (depart = e.touches[0].clientX)}
         ontouchend={(e) => { const d = e.changedTouches[0].clientX - depart; if (Math.abs(d) > 50) aller(d < 0 ? 1 : -1) }}>
      {#key p.id}
        {#if p.video && video}<video src={video(p.id)} poster={image(p.id, true)} controls playsinline preload="metadata"></video>
        {:else}<img src={image(p.id, true)} alt="" />{/if}
      {/key}
      <Croix label="Revenir à l'album" onclick={() => (vue = null)} />
      {#if album.photos.length > 1}
        <button type="button" class="rond avant" aria-label="Photo précédente" onclick={() => aller(-1)}>‹</button>
        <button type="button" class="rond apres" aria-label="Photo suivante" onclick={() => aller(1)}>›</button>
      {/if}
      {#if sous}
        <div class="sous" ontouchstart={(e) => e.stopPropagation()} ontouchend={(e) => e.stopPropagation()}>
          <p class="compteur">{vue + 1} / {album.photos.length}</p>{@render sous(p)}
        </div>
      {:else}<p class="pied">{vue + 1} / {album.photos.length}</p>{/if}
    </div>
  {/if}
</div>

<style>
  .album { position: fixed; inset: 0; z-index: 60; overflow-y: auto; background: var(--background, #151311);
    padding: calc(1rem + env(safe-area-inset-top)) max(1rem, env(safe-area-inset-right)) calc(2rem + env(safe-area-inset-bottom)) max(1rem, env(safe-area-inset-left)); }
  header { display: flex; align-items: flex-start; gap: 1rem; max-width: 72rem; margin: 0 auto 1rem; padding-right: 3.5rem; }
  .titre { flex: 1; min-width: 0; }
  .sur { margin: 0; font-size: var(--text-petit); letter-spacing: 0.08em; text-transform: uppercase; opacity: 0.7; }
  h2 { margin: 0.1rem 0 0; font-size: var(--text-grand); font-weight: 300; letter-spacing: -0.01em; overflow-wrap: anywhere; }
  .compte { margin: 0.2rem 0 0; font-size: var(--text-secondaire); opacity: 0.7; }
  .grille { list-style: none; margin: 0 auto; padding: 0; max-width: 72rem; display: grid; gap: 4px; grid-template-columns: repeat(auto-fill, minmax(min(26vw, 8.5rem), 1fr)); }
  .grille button { position: relative; display: block; width: 100%; aspect-ratio: 1; padding: 0; border: 0; background: rgb(255 255 255 / 0.05); cursor: pointer; overflow: hidden; border-radius: 3px; }
  .grille img { width: 100%; height: 100%; object-fit: cover; display: block; }
  .lecture { position: absolute; right: 6px; bottom: 4px; color: #fff; text-shadow: 0 1px 3px #000; font-size: var(--text-secondaire); }
  .vide { max-width: 72rem; margin: 2rem auto; opacity: 0.8; }
  .rond { display: grid; place-items: center; width: 2.75rem; height: 2.75rem; flex: none; border-radius: 999px; border: 1px solid rgb(255 255 255 / 0.2);
    background: rgb(0 0 0 / 0.45); color: #fff; font-size: var(--text-intertitre); cursor: pointer; }
  .grand { position: fixed; inset: 0; z-index: 61; display: grid; place-items: center; background: #000; }
  .grand img, .grand video { max-width: 100vw; max-height: 100dvh; object-fit: contain; }
  .grand .avant, .grand .apres { position: absolute; top: 50%; transform: translateY(-50%); font-size: var(--text-titre); }
  .grand .avant { left: max(0.5rem, env(safe-area-inset-left)); }
  .grand .apres { right: max(0.5rem, env(safe-area-inset-right)); }
  .signale { position: absolute; left: 4px; bottom: 4px; padding: 0.05rem 0.4rem; border-radius: 999px; font-size: var(--text-petit); font-weight: 600;
    background: color-mix(in srgb, var(--app, #a98fd8) 85%, black); color: var(--app-contraste, #1b1230); }
  /* 0.17 : sous la photo en grand, « Pas la bonne année ? » (l'invité) : une bande en bas, lisible sur iPhone */
  .sous { position: absolute; left: 0; right: 0; bottom: 0; max-height: 70dvh; overflow-y: auto; color: #f2ece2;
    padding: 0.5rem max(1rem, env(safe-area-inset-right)) calc(0.75rem + env(safe-area-inset-bottom)) max(1rem, env(safe-area-inset-left));
    background: linear-gradient(transparent, rgb(0 0 0 / 0.85) 30%); }
  .compteur { margin: 0 0 0.1rem; text-align: center; font-size: var(--text-secondaire); opacity: 0.8; }
  .pied { position: absolute; bottom: calc(0.75rem + env(safe-area-inset-bottom)); left: 0; right: 0; text-align: center; color: #fff; opacity: 0.8; font-size: var(--text-secondaire); margin: 0; }
</style>
