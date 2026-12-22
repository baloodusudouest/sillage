<script>
  // « À traiter » : seulement ce qui attend une décision du propriétaire (format.md § 1). Lu sur GET /api/maison/a-traiter (le même
  // calcul que celui de l'Anneau). Deux tuiles possibles :
  //  - « Sans date de naissance » : les personnes dont l'âge ne se calcule pas (leur chemin est rangé par année) ; la date se
  //    met sur leur fiche dans Immich. Les noms viennent de GET /api/a-traiter (l'Anneau n'en lit que le nombre) ;
  //  - « Dossier de données » : le dossier de données refuse l'écriture (jamais acceptable).
  // Une tuile à 0 ne s'affiche pas ; tout à 0 : « Rien à traiter. ». L'Anneau ouvre cet écran sur une tuile par
  // « #/a-traiter?tuile=<id> » (AllerALaTuile).
  import { onMount } from 'svelte'
  import { api } from '$lib/api.js'
  import Tuile from '$lib/components/Tuile.svelte'
  import Attente from '$lib/components/Attente.svelte'
  import Vide from '$lib/components/Vide.svelte'
  import Repliable from '$lib/components/Repliable.svelte'
  import AllerALaTuile from '$lib/services/AllerALaTuile.svelte'

  let { onmaj = () => {}, ondeconnecte = null } = $props()
  let donnees = $state(null)
  let detail = $state(null)
  let erreur = $state('')
  let lecture = $state(false)

  async function lire() {
    lecture = true
    try {
      donnees = await api.get('/api/maison/a-traiter')
      erreur = donnees.erreur || ''
      onmaj(donnees.total ?? 0)
      if ((donnees.tuiles ?? []).some((t) => t.id === 'sans-naissance' && t.nombre > 0)) {
        try { detail = await api.get('/api/a-traiter') } catch { detail = null }
      } else {
        detail = null
      }
    } catch (err) {
      if (err.statut === 401) ondeconnecte?.()
      else erreur = err.message
    }
    lecture = false
  }

  onMount(() => {
    lire()
    const id = setInterval(lire, 30000)
    return () => clearInterval(id)
  })

  const tuiles = $derived((donnees?.tuiles ?? []).filter((t) => t.nombre > 0))
  const personnes = $derived(detail?.sans_naissance ?? [])
</script>

<header class="mb-5">
  <h1 class="titre">À traiter</h1>
</header>

{#if erreur && !donnees?.tuiles?.length}
  <Vide titre="Le calcul ne s'est pas fait." texte={erreur} action={{ libelle: 'Vérifier', onclick: lire }} />
{:else if !donnees}
  <Attente nombre={2} libelle="Lecture de ce qui attend…" />
{:else if tuiles.length === 0}
  <Vide ton="calme" titre="Rien à traiter." />
{:else}
  <div class="grid grid-cols-2 gap-3 md:grid-cols-3 md:gap-4">
    {#each tuiles as t (t.id)}
      <div id={t.id} class="min-w-0 outline-none {t.id === 'sans-naissance' ? 'col-span-2 md:col-span-3' : ''}" tabindex="-1">
        <Tuile etiquette={t.nom} class="h-full">
          <p class="chiffre text-affiche">{t.nombre}</p>
          {#if t.id === 'sans-naissance'}
            <p class="text-secondaire text-muted-foreground">
              Leur chemin est rangé par année au lieu de l'âge. Ajoute leur date de naissance sur leur fiche dans Immich.
            </p>
            {#if personnes.length}
              <Repliable titre="Les personnes" nombre={personnes.length}>
                <ul class="grid grid-cols-1 gap-1 p-2 sm:grid-cols-2" aria-label="Personnes sans date de naissance">
                  {#each personnes as p (p.id)}
                    <li><a href={'#/chemin/' + p.id} class="flex min-h-11 items-center rounded-lg px-3 text-courant hover:bg-muted/40">{p.nom}</a></li>
                  {/each}
                </ul>
              </Repliable>
            {/if}
          {:else if t.id === 'donnees'}
            <p class="text-secondaire text-muted-foreground">
              Le dossier de données de Sillage refuse l'écriture : ni les corrections, ni les réglages, ni les sillages préparés ne
              peuvent être gardés. Vérifie la place libre et les droits du volume.
            </p>
          {/if}
        </Tuile>
      </div>
    {/each}
  </div>
  {#if lecture}<p class="sr-only" role="status">Mise à jour…</p>{/if}
{/if}
<AllerALaTuile pret={!!donnees} />
