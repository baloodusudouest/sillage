<script>
  // Navigation commune aux applis (0.2.0, revue en 0.17.0) : rail à gauche sur PC (l'icône de l'appli, son nom, la version en
  // bas), barre d'icônes collée en bas sur iPhone (lib/components/Rail.svelte). Entrées, dans cet ordre (format.md § 1) :
  // « À traiter » en premier (avec son nombre), puis les écrans de travail (« Sillages », « Chambres »), puis « Connexion » et
  // « Réglages » en dernier. L'appli s'ouvre sur « Sillages » (ECRAN_PRINCIPAL, lib/config.js) quand l'adresse est vide ; une
  // adresse précise ouvre toujours l'écran demandé (« #/a-traiter?tuile=… » : contrat 4, l'Anneau).
  // Le chemin d'une personne (« #/chemin/<id>/<étape> ») est un écran posé sur « Sillages » : le rail garde « Sillages » allumé.
  // /invite/<jeton> est la page d'un invité des chambres : ni mot de passe, ni rail.
  import { onMount } from 'svelte'
  import { fly } from 'svelte/transition'
  import ListTodo from '@lucide/svelte/icons/list-todo'
  import Waves from '@lucide/svelte/icons/waves'
  import BedDouble from '@lucide/svelte/icons/bed-double'
  import Network from '@lucide/svelte/icons/network'
  import SlidersHorizontal from '@lucide/svelte/icons/sliders-horizontal'
  import { api } from '$lib/api.js'
  import { NOM_APPLI, ICONE_APPLI, ECRAN_PRINCIPAL } from '$lib/config.js'
  import Rail from '$lib/components/Rail.svelte'
  import Changelog from '$lib/components/Changelog.svelte'
  import Connexion from './pages/Connexion.svelte'
  import Sillages from './pages/Sillages.svelte'
  import Chemin from './pages/Chemin.svelte'
  import Invite from './pages/Invite.svelte'
  import ATraiter from './pages/ATraiter.svelte'
  import EcranConnexion from './pages/EcranConnexion.svelte'
  import Chambres from './pages/Chambres.svelte'
  import Reglages from './pages/Reglages.svelte'

  // Menu : À traiter, puis le travail de l'appli, puis Connexion et Réglages
  const onglets = [
    { page: 'a-traiter', nom: 'À traiter', icone: ListTodo },
    { page: 'sillages', nom: 'Sillages', icone: Waves },
    { page: 'chambres', nom: 'Chambres', icone: BedDouble },
    { page: 'connexion', nom: 'Connexion', icone: Network },
    { page: 'reglages', nom: 'Réglages', icone: SlidersHorizontal },
  ]
  const connues = onglets.map((o) => o.page)

  const jetonInvite = location.pathname.match(/^\/invite\/([A-Za-z0-9_-]+)\/?$/)?.[1] || ''
  let connecte = $state(null) // null : on ne sait pas encore
  let session = $state({ version: '', lecture_seule: false, origine_lecture_seule: '' })
  let aTraiter = $state(0)
  let changelog = $state(false)
  let retourFocus = $state(null)
  function ouvrirChangelog() { retourFocus = document.activeElement; changelog = true }

  // Adresse -> { page, id, etape, onglet } : adresse vide : écran principal ; adresse inconnue : réécrite vers l'écran
  // principal (l'adresse affichée dit vrai).
  function lireRoute() {
    const [page, id, etape] = location.hash.replace(/^#\/?/, '').split('?')[0].split('/')
    if (page === 'chemin' && id) return { page, id, etape: etape ? decodeURIComponent(etape) : '', onglet: 'sillages' }
    if (!page) return { page: ECRAN_PRINCIPAL, onglet: ECRAN_PRINCIPAL }
    if (connues.includes(page)) return { page, onglet: page }
    history.replaceState(null, '', '#/' + ECRAN_PRINCIPAL)
    return { page: ECRAN_PRINCIPAL, onglet: ECRAN_PRINCIPAL }
  }
  let route = $state(lireRoute())

  const entrees = $derived(onglets.map((o) => (o.page === 'a-traiter' && aTraiter > 0 ? { ...o, compteur: aTraiter } : o)))

  async function verifier() {
    try {
      const s = await api.get('/api/session')
      session = s
      connecte = s.connecte
      if (connecte) lireATraiter()
    } catch {
      connecte = false
    }
  }

  async function lireATraiter() {
    try { aTraiter = (await api.get('/api/maison/a-traiter')).total ?? 0 } catch { /* le compteur se tait */ }
  }

  async function deconnecter() {
    try { await api.post('/api/deconnexion') } catch { /* déjà déconnecté */ }
    connecte = false
  }
  const dehors = () => (connecte = false)

  onMount(() => {
    if (jetonInvite) return undefined
    verifier()
    const id = setInterval(() => { if (connecte) lireATraiter() }, 60000)
    return () => clearInterval(id)
  })
</script>

<svelte:window onhashchange={() => (route = lireRoute())} />

{#if jetonInvite}
  <Invite jeton={jetonInvite} />
{:else if connecte === false}
  <Connexion onconnecte={verifier} />
{:else if connecte}
  <!-- Modale ouverte : tout le reste est inerte (ni focus, ni lecteur d'écran, ni clic derrière le panneau) -->
  <div class="md:pl-52" inert={changelog}>
    <Rail nom={NOM_APPLI} icone={ICONE_APPLI} {entrees} liens={[]} page={route.onglet} version={session.version} onversion={ouvrirChangelog} />

    <main
      class="mx-auto max-w-5xl px-[max(1rem,env(safe-area-inset-left))] pt-[calc(1.25rem+env(safe-area-inset-top))] pb-[calc(6rem+env(safe-area-inset-bottom))] md:px-8 md:pt-8 md:pb-10"
    >
      {#key route.page + (route.id || '')}
        <div in:fly={{ y: 6, duration: 180 }}>
          {#if route.page === 'chemin'}
            <Chemin id={route.id} etapeVoulue={route.etape} ondeconnecte={dehors} />
          {:else if route.page === 'a-traiter'}
            <ATraiter onmaj={(n) => (aTraiter = n)} ondeconnecte={dehors} />
          {:else if route.page === 'chambres'}
            <Chambres ondeconnecte={dehors} />
          {:else if route.page === 'connexion'}
            <EcranConnexion lectureSeule={session.lecture_seule} ondeconnecte={dehors} />
          {:else if route.page === 'reglages'}
            <Reglages {session} {deconnecter} onversion={ouvrirChangelog} />
          {:else}
            <Sillages ondeconnecte={dehors} />
          {/if}
        </div>
      {/key}
    </main>
  </div>
  <Changelog ouvert={changelog} retour={retourFocus} onferme={() => (changelog = false)} />
{/if}
