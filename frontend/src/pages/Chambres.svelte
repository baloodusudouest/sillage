<script>
  // 0.6 : les pages que Home Assistant a préparées pour les chambres (séjour programmé ou en cours).
  // Lecture seule : c'est HA qui les crée et les retire. L'aperçu est la page même que verront les invités.
  import { onMount } from 'svelte'
  import BedDouble from '@lucide/svelte/icons/bed-double'
  import { api } from '$lib/api.js'
  import { periode } from '$lib/dates.js'
  import { dateHeure } from '$lib/dates.ts'
  import { Button } from '$lib/components/ui/button/index.js'
  import Attente from '$lib/components/Attente.svelte'
  import Vide from '$lib/components/Vide.svelte'
  import Invite from './Invite.svelte'

  let { ondeconnecte } = $props()
  let liste = $state(null)
  let erreur = $state('')
  let rang = $state(0)
  let heureNuit = $state(2)
  // 0.13 : la frise est préparée d'avance ; on dit quand
  const prete = (iso) => (iso ? `Frise préparée le ${dateHeure(iso)} · refaite chaque nuit à ${heureNuit} h avec les nouvelles photos` : 'Frise en préparation…')
  const vue = $derived(liste?.[Math.min(rang, liste.length - 1)] || null)
  const nomChambre = (c) => 'Chambre ' + c.charAt(0).toUpperCase() + c.slice(1)
  const et = (noms) => (noms.length < 2 ? noms.join('') : noms.slice(0, -1).join(', ') + ' et ' + noms.at(-1))
  const quand = (c) => (c.du ? periode(c.du, c.au) : `jusqu'au ${periode(c.au)}`)

  onMount(async () => {
    try { const r = await api.get('/api/chambres'); liste = r.chambres; heureNuit = r.heure_nuit ?? 2 }
    catch (err) { if (err.statut === 401) ondeconnecte?.(); else erreur = 'Sillage ne répond pas pour l\'instant.' }
  })
</script>

<header class="mb-5">
  <h1 class="titre">Chambres</h1>
</header>

{#if erreur}
  <p class="text-secondaire text-destructive" role="alert">{erreur}</p>
{:else if !liste}
  <Attente nombre={2} libelle="Lecture des chambres…" />
{:else if !liste.length}
  <Vide titre="Aucun invité programmé dans les chambres." texte="Registre annonce un séjour, Sillage prépare la page de la chambre : elle apparaîtra ici.">
    <BedDouble class="size-8 text-muted-foreground" aria-hidden="true" />
  </Vide>
{:else}
  {#if liste.length > 1}
    <div class="mb-4 flex flex-wrap gap-2" role="group" aria-label="Chambre">
      {#each liste as c, i}
        <Button variant={i === rang ? 'default' : 'outline'} aria-pressed={i === rang} onclick={() => (rang = i)}>{nomChambre(c.chambre)}</Button>
      {/each}
    </div>
  {/if}
  <section class="mb-5 rounded-2xl border bg-card px-5 py-4" aria-label={nomChambre(vue.chambre)}>
    <h2 class="flex items-center gap-2 text-intertitre font-semibold"><BedDouble class="size-5 text-app-texte" aria-hidden="true" />{nomChambre(vue.chambre)}</h2>
    <p class="mt-1 text-secondaire">{et(vue.noms)} · {quand(vue)}</p>
    {#if vue.introuvables.length}
      <p class="mt-1 text-secondaire text-destructive">{et(vue.introuvables)} : pas de personne de ce nom dans Immich. Le nom doit s'écrire comme dans Immich, ou la personne a un homonyme.</p>
    {/if}
    <p class="mt-1 text-petit text-muted-foreground">{prete(vue.prete_le)}</p>
    <p class="mt-2 text-petit text-muted-foreground">Ce qu'affichera le tableau de bord de la chambre. Lecture seule : Registre crée et retire cette page.</p>
  </section>
  {#key vue.jeton}
    <div class="pt-2"><Invite jeton={vue.jeton} apercu /></div>
  {/key}
{/if}
