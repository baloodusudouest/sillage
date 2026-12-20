<script>
  // « Connexion » : l'écran commun des services (Services, signé), et, SOUS la fiche du service ouvert, les réglages propres à
  // ce lien (`reglages` de la fiche, avec leur « Enregistrer ») : les deux tags de Chambre noire (début des tags d'estimation,
  // tag des scans non datés) ne sont plus dans Réglages (charte § 9). Services ne sait pas les dessiner : ils vivent juste en
  // dessous et suivent la tuile ouverte (aria-expanded) ; avec peu de services (pas de tuiles), tout est montré.
  // Sillage ne fait que lire chez ses services : aucun geste sur les fiches.
  import { onMount } from 'svelte'
  import Services from '$lib/services/Services.svelte'
  import ReglagesLien from '$lib/connexion/ReglagesLien.svelte'

  let { lectureSeule = false, ondeconnecte = null } = $props()
  let racine = $state(null)
  let ouvert = $state('')            // id du service dont la fiche est ouverte ; « * » : pas de tuiles, tout est montré
  let services = $state([])

  const choisis = $derived(ouvert === '*' ? services : services.filter((s) => s.id === ouvert))
  const liens = $derived(choisis.filter((s) => s.reglages?.length))

  function suivre() {
    if (!racine) return
    const tuiles = racine.querySelectorAll('[id^="tuile-"]')
    if (!tuiles.length) { ouvert = services.length && services.length <= 3 ? '*' : ''; return }
    const t = racine.querySelector('[id^="tuile-"][aria-expanded="true"]')
    ouvert = t ? t.id.slice('tuile-'.length) : ''
  }
  async function lireServices() {
    try {
      const r = await fetch('/api/maison/services', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      if (r.status === 401) { ondeconnecte?.(); return }
      services = (await r.json()).services ?? []
      suivre()
    } catch { services = [] }
  }
  onMount(() => {
    lireServices()
    const observateur = new MutationObserver(suivre)
    observateur.observe(racine, { subtree: true, childList: true, attributes: true, attributeFilter: ['aria-expanded'] })
    suivre()
    return () => observateur.disconnect()
  })
</script>

<div bind:this={racine}>
  <Services {lectureSeule} {ondeconnecte} />
  <div id="extras-connexion" class="min-w-0" aria-label="Ce qui est propre à ce lien">
    {#each liens as s (s.id)}<ReglagesLien reglages={s.reglages} titre="Réglages : {s.nom}" />{/each}
  </div>
</div>
