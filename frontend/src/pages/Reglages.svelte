<script>
  // « Réglages » (socle 0.17.0, format.md § 8) : seulement ce qui est propre à l'appli, regroupé par fonction ; puis le
  // commun, toujours dans cet ordre : Restaurer les réglages, Journal, lignes d'état, version et déconnexion.
  //  - « Le chemin » : comment le chemin d'une personne se fait (mots des temps forts, dossiers muets, place des vignettes),
  //    un seul « Enregistrer » (en pourtour seul tant que rien n'a changé). Les deux tags de Chambre noire ne sont plus ici :
  //    ils sont réglés sur la fiche « Chambre noire » de Connexion (charte § 9).
  //  - « Les hôtes de la maison » : Ajouter et Retirer valent tout de suite (chaque geste est au Journal et s'annule).
  //  - « Les sillages préparés » : l'état de la préparation et « Préparer maintenant ».
  //  - Aucun nom de variable, d'identifiant ni de date au format machine à l'écran.
  import { onMount } from 'svelte'
  import { api } from '$lib/api.js'
  import { NOM_APPLI } from '$lib/config.js'
  import { dateCourte, dateHeure } from '$lib/dates.ts'
  import { Button } from '$lib/components/ui/button/index.js'
  import BoutonMaintenu from '$lib/components/BoutonMaintenu.svelte'
  import Champ from '$lib/components/Champ.svelte'
  import Journal from '$lib/components/Journal.svelte'
  import Repliable from '$lib/components/Repliable.svelte'

  let { session, deconnecter, onversion = () => {} } = $props()

  // Noms affichés des réglages : la table du serveur (`noms`, la même que celle du Journal) ; jamais le nom technique d'une clé inconnue.
  let noms = $state({})
  let champs = $state({})
  const nom = (cle) => noms[cle] ?? 'Un autre réglage'
  let journal = $state(null)           // le Journal est rechargé par journal.lire(), jamais recréé

  // ------------------------------------------------------------ le chemin
  let reglages = $state(null)
  let brouillon = $state({ mots: '', dossiers_muets: '', cache_mo: '' })
  let messageChemin = $state('')
  let erreurs = $state({})
  let enregistrement = $state(false)
  const liste = (texte) => texte.split(',').map((x) => x.trim()).filter(Boolean)
  const enTexte = (r) => ({ mots: (r.mots || []).join(', '), dossiers_muets: (r.dossiers_muets || []).join(', '), cache_mo: String(r.cache_mo ?? '') })
  const modifie = $derived(!!reglages && JSON.stringify(brouillon) !== JSON.stringify(enTexte(reglages)))

  // `remettre` : le brouillon du bloc « Le chemin » repart des valeurs du serveur. Faux quand le geste vient d'un autre bloc
  // (hôtes) ou du Journal : ce que tu as tapé sans l'enregistrer reste là.
  function prendre(rep, remettre = true) {
    if (rep.noms) noms = rep.noms
    if (rep.champs) champs = rep.champs
    reglages = rep.reglages
    if (remettre) brouillon = enTexte(rep.reglages)
    hotes = rep.reglages.hotes || []
  }

  async function lireReglages() {
    try {
      prendre(await api.get('/api/reglages'), !modifie)
    } catch (err) {
      messageChemin = err.message
    }
  }

  async function enregistrer(e) {
    e.preventDefault()
    enregistrement = true
    messageChemin = ''
    erreurs = {}
    const place = brouillon.cache_mo.trim()
    try {
      prendre(await api.put('/api/reglages', {
        mots: liste(brouillon.mots), dossiers_muets: liste(brouillon.dossiers_muets),
        cache_mo: /^\d+$/.test(place) ? Number(place) : place,
      }))
      messageChemin = 'Réglage enregistré. Les chemins et les pages des chambres suivent tout de suite.'
      journal?.lire()
    } catch (err) {
      if (err.champ) erreurs = { [err.champ]: err.message }
      else messageChemin = err.message
    }
    enregistrement = false
  }

  // ------------------------------------------------------------ les hôtes (0.7)
  // Dans la frise de plusieurs invités, chacun garde ses photos seul ou avec eux.
  let hotes = $state([])
  let personnes = $state([])
  let choisi = $state('')
  let messageHotes = $state('')
  const libres = $derived(personnes.filter((p) => !hotes.some((h) => h.id === p.id)))

  async function lirePersonnes() {
    try { personnes = (await api.get('/api/personnes')).personnes } catch { /* la liste de choix reste vide */ }
  }
  async function garderHotes(ids, dit) {
    messageHotes = ''
    try {
      prendre(await api.put('/api/reglages', { hotes: ids }), false)
      messageHotes = dit
      journal?.lire()
    } catch (err) {
      messageHotes = err.message
    }
  }
  function ajouter() {
    if (!choisi) return
    const id = choisi
    choisi = ''
    garderHotes([...hotes.map((h) => h.id), id], 'Hôte ajouté.')
  }

  // ------------------------------------------------------------ sillages préparés (0.25)
  let etatSillages = $state(null)
  let messageSillages = $state('')
  let minuteur = null
  async function lireSillages() {
    try { etatSillages = await api.get('/api/sillages') } catch { etatSillages = null }
    clearTimeout(minuteur)
    if (etatSillages?.preparation?.en_cours) minuteur = setTimeout(lireSillages, 2000)
  }
  async function preparer() {
    messageSillages = ''
    try {
      await api.post('/api/sillages/preparer', {})
      messageSillages = 'Préparation lancée, en fond.'
      journal?.lire()
    } catch (err) {
      messageSillages = err.message
    }
    setTimeout(lireSillages, 500)
  }

  // ------------------------------------------------------------ restaurer
  let dates = $state(null)          // null : pas encore demandé
  let choisie = $state('')
  let apercu = $state(null)         // { le, version, differences }
  let confirmer = $state(false)
  let messageRestaurer = $state('')
  let attente = $state(false)
  let lectureDates = $state(false)

  async function lireDates() {
    messageRestaurer = ''
    lectureDates = true
    try {
      dates = (await api.get('/api/restaurer')).dates
      if (dates.length && !choisie) await choisir(dates[0])
    } catch (err) {
      dates = []
      messageRestaurer = err.message
    }
    lectureDates = false
  }

  async function choisir(le) {
    choisie = le
    apercu = null
    confirmer = false
    messageRestaurer = ''
    if (!le) return
    try {
      apercu = await api.get('/api/restaurer?le=' + encodeURIComponent(le))
    } catch (err) {
      messageRestaurer = err.message
    }
  }

  async function restaurer() {
    attente = true
    try {
      const r = await api.post('/api/restaurer', { le: choisie })
      prendre(r)
      messageRestaurer = `${r.appliques.length} réglage${r.appliques.length > 1 ? 's' : ''} restauré${r.appliques.length > 1 ? 's' : ''}`
        + (r.ignores.length ? ` ; ignoré${r.ignores.length > 1 ? 's' : ''} (valeur d'une autre version) : ${r.ignores.map(nom).join(', ')}.` : '.')
      apercu = { ...apercu, differences: [] }
      journal?.lire()
    } catch (err) {
      messageRestaurer = err.message
    }
    confirmer = false
    attente = false
  }

  function valeur(v) {
    if (v === true) return 'oui'
    if (v === false) return 'non'
    if (v === '' || v === null || v === undefined) return '(vide)'
    if (Array.isArray(v)) return v.length ? v.map((x) => x?.nom ?? x).join(', ') : '(vide)'
    return String(v)
  }

  // ------------------------------------------------------------ lignes d'état (GET /api/etat)
  let etat = $state(null)
  let erreurEtat = $state(false)
  async function lireEtat() {
    try { etat = await api.get('/api/etat') } catch { erreurEtat = true }
  }
  const lectureSeule = $derived(etat ? etat.lecture_seule : session.lecture_seule)

  onMount(() => {
    lireReglages()
    lirePersonnes()
    lireSillages()
    lireEtat()
    return () => clearTimeout(minuteur)
  })
</script>

<header class="mb-5">
  <h1 class="titre">Réglages</h1>
</header>

<div class="grid gap-3 md:grid-cols-2 md:gap-4">
  <section class="flex min-w-0 flex-col gap-4 rounded-2xl border bg-card p-5 md:col-span-2" aria-label="Le chemin">
    <div>
      <h2 class="text-intertitre font-semibold">Le chemin</h2>
      <p class="mt-1 text-secondaire text-muted-foreground">
        Une étape réunit les photos d'une personne prises à moins de deux jours les unes des autres. Elle porte le nom de l'album de sa
        photo phare, sinon celui de son dossier, sinon sa date. Un temps fort est une étape dont le nom contient un des mots ci-dessous.
        Les listes se séparent par des virgules.
      </p>
    </div>
    {#if !reglages}
      <p class="text-secondaire text-muted-foreground" role="status">{messageChemin || 'Lecture des réglages…'}</p>
    {:else}
      <form class="flex flex-col gap-4" onsubmit={enregistrer}>
        <Champ label={nom('mots')} aide="Vide : la liste de départ (mariage, baptême, anniversaire, Noël, vacances…)." erreur={erreurs.mots ?? ''}>
          <textarea rows="2" bind:value={brouillon.mots}
                    class="min-w-0 rounded-lg border border-input bg-transparent px-3 py-2 text-courant outline-none focus:border-ring"></textarea>
        </Champ>
        <Champ label={nom('dossiers_muets')} aide="Noms de dossier qui ne disent rien de l'évènement, en plus de ceux que Sillage connaît déjà." erreur={erreurs.dossiers_muets ?? ''}>
          <textarea rows="2" bind:value={brouillon.dossiers_muets}
                    class="min-w-0 rounded-lg border border-input bg-transparent px-3 py-2 text-courant outline-none focus:border-ring"></textarea>
        </Champ>
        <Champ class="sm:max-w-xs" label="{nom('cache_mo')} (Mo)" aide="Vignettes gardées sur le disque de Sillage. 0 : aucune." erreur={erreurs.cache_mo ?? ''}>
          <input type="text" inputmode="numeric" bind:value={brouillon.cache_mo}
                 class="h-(--hauteur-bouton) min-w-0 rounded-lg border border-input bg-transparent px-3 text-courant outline-none focus:border-ring" />
        </Champ>
        <div class="flex flex-wrap items-center gap-3">
          <Button type="submit" attente={!modifie} disabled={enregistrement}>{enregistrement ? 'Enregistrement…' : 'Enregistrer'}</Button>
          {#if messageChemin}<p class="min-w-0 text-secondaire" role="status">{messageChemin}</p>{/if}
        </div>
      </form>
    {/if}
  </section>

  <section class="flex min-w-0 flex-col gap-4 rounded-2xl border bg-card p-5 md:col-span-2" aria-label="Les hôtes de la maison">
    <div>
      <h2 class="text-intertitre font-semibold">Les hôtes de la maison</h2>
      <p class="mt-1 text-secondaire text-muted-foreground">
        Quand une chambre reçoit plusieurs invités, leur frise montre les moments où ils sont ensemble, et pour chacun ses photos seul
        ou avec les hôtes. Une photo où il y a quelqu'un d'autre n'y entre pas. Ajouter ou retirer un hôte vaut tout de suite.
      </p>
    </div>
    <Repliable titre="Hôtes choisis" nombre={hotes.length}>
      <ul class="flex flex-col divide-y px-2" aria-label="Hôtes choisis">
        {#each hotes as h (h.id)}
          <li class="flex min-h-11 items-center justify-between gap-3 text-courant">
            <span class="min-w-0 break-words">{h.nom}</span>
            <BoutonMaintenu nom={'Retirer ' + h.nom} onconfirme={() => garderHotes(hotes.filter((x) => x.id !== h.id).map((x) => x.id), 'Hôte retiré.')} />
          </li>
        {:else}
          <li class="py-2 text-secondaire text-muted-foreground">Aucun hôte : chaque invité ne garde que ses photos seul.</li>
        {/each}
      </ul>
    </Repliable>
    <div class="flex flex-wrap items-center gap-2">
      <label for="hote" class="sr-only">Ajouter un hôte</label>
      <select id="hote" bind:value={choisi}
              class="h-(--hauteur-bouton) min-w-0 flex-1 rounded-lg border border-input bg-card px-3 text-courant outline-none focus:border-ring sm:max-w-xs">
        <option value="">Choisir une personne…</option>
        {#each libres as p (p.id)}<option value={p.id}>{p.nom}</option>{/each}
      </select>
      <Button variant="outline" onclick={ajouter} disabled={!choisi}>Ajouter</Button>
    </div>
    {#if messageHotes}<p class="text-secondaire" role="status">{messageHotes}</p>{/if}
  </section>

  <section class="flex min-w-0 flex-col gap-4 rounded-2xl border bg-card p-5 md:col-span-2" aria-label="Les sillages préparés">
    <div>
      <h2 class="text-intertitre font-semibold">Les sillages préparés</h2>
      <p class="mt-1 text-secondaire text-muted-foreground">
        Le sillage de chaque personne de carnet est préparé d'avance, vérifié chaque nuit et refait en entier dans la nuit du mardi :
        il s'ouvre sans attendre.
      </p>
    </div>
    {#if etatSillages}
      {@const p = etatSillages.preparation}
      <p class="text-secondaire" role="status">
        {etatSillages.prets} sur {etatSillages.carnet} prêt{etatSillages.prets > 1 ? 's' : ''}{etatSillages.plus_recent ? ' · dernier préparé le ' + dateHeure(etatSillages.plus_recent) : ''}{p.fin && !p.en_cours ? ' · ' + p.refaits + ' refait' + (p.refaits > 1 ? 's' : '') + ' à la dernière préparation' : ''}
      </p>
      {#if p.en_cours}
        <p class="text-secondaire text-muted-foreground">En cours : {p.faits} sur {p.total}…</p>
      {/if}
      {#if etatSillages.en_erreur || p.derniere_erreur}
        <p class="text-secondaire text-destructive">{etatSillages.en_erreur ? etatSillages.en_erreur + ' sillage' + (etatSillages.en_erreur > 1 ? 's' : '') + " pas à jour (l'ancien reste affiché). " : ''}{p.derniere_erreur}</p>
      {/if}
    {/if}
    <div class="flex flex-wrap items-center gap-3">
      <Button variant="relancer" onclick={preparer} disabled={etatSillages?.preparation?.en_cours}>Préparer les sillages maintenant</Button>
      {#if messageSillages}<p class="min-w-0 text-secondaire" role="status">{messageSillages}</p>{/if}
    </div>
  </section>

  <section class="flex min-w-0 flex-col gap-4 rounded-2xl border bg-card p-5 md:col-span-2" aria-label="Restaurer les réglages">
    <div>
      <h2 class="text-intertitre font-semibold">Restaurer les réglages</h2>
      <p class="mt-1 text-secondaire text-muted-foreground">Reprendre les réglages d'un jour gardé par l'Anneau. Seuls les réglages de l'appli changent.</p>
    </div>
    {#if dates === null}
      <div><Button variant="outline" onclick={lireDates} disabled={lectureDates}>{lectureDates ? 'Lecture…' : 'Voir les sauvegardes'}</Button></div>
    {:else if dates.length === 0}
      <p class="text-secondaire text-muted-foreground" role="status">{messageRestaurer || "L'Anneau n'a encore aucune sauvegarde de cette appli."}</p>
      <div><Button variant="outline" onclick={lireDates} disabled={lectureDates}>Vérifier</Button></div>
    {:else}
      <Champ label="Sauvegarde du">
        <select
          id="date-sauvegarde"
          value={choisie}
          onchange={(e) => choisir(e.currentTarget.value)}
          class="h-(--hauteur-bouton) min-w-0 rounded-lg border border-input bg-card px-3 text-courant outline-none focus:border-ring"
        >
          {#each dates as d}<option value={d}>{dateCourte(d)}</option>{/each}
        </select>
      </Champ>
      {#if apercu}
        {#if apercu.differences.length === 0}
          <p class="text-secondaire text-muted-foreground">Rien ne diffère des réglages actuels.</p>
        {:else}
          <ul class="flex flex-col divide-y rounded-xl border" aria-label="Différences">
            {#each apercu.differences as d}
              <li class="flex min-w-0 flex-col gap-0.5 px-3 py-2 text-secondaire">
                <span class="font-medium">{nom(d.cle)}</span>
                <span class="min-w-0 break-words text-muted-foreground">
                  {valeur(d.actuel)} <span aria-hidden="true">→</span><span class="sr-only">devient</span> <span class="text-foreground">{valeur(d.sauve)}</span>
                </span>
              </li>
            {/each}
          </ul>
          {#if confirmer}
            <div class="flex flex-wrap items-center gap-2" role="group" aria-label="Confirmer la restauration">
              <span class="text-secondaire">Remplacer {apercu.differences.length} réglage{apercu.differences.length > 1 ? 's' : ''} ?</span>
              <Button variant="valider" onclick={restaurer} disabled={attente}>Confirmer</Button>
              <Button variant="outline" onclick={() => (confirmer = false)}>Annuler</Button>
            </div>
          {:else}
            <div><Button onclick={() => (confirmer = true)}>Restaurer</Button></div>
          {/if}
        {/if}
      {/if}
      {#if messageRestaurer}<p class="text-secondaire" role="status">{messageRestaurer}</p>{/if}
    {/if}
  </section>

  <div class="min-w-0 md:col-span-2"><Journal bind:this={journal} onchange={() => { lireReglages(); lireSillages() }} /></div>

  <section class="rounded-2xl border bg-card p-5 md:col-span-2" aria-label="État">
    <h2 class="text-intertitre font-semibold">État</h2>
    <dl class="mt-3 grid gap-x-6 gap-y-2 text-secondaire sm:grid-cols-[auto_1fr]">
      <dt class="text-muted-foreground">Données</dt>
      <dd>{#if etat}{etat.donnees_ecriture ? 'écriture possible' : 'écriture refusée'}{:else if erreurEtat}état indisponible{:else}lecture…{/if}</dd>
      <dt class="text-muted-foreground">Écriture</dt>
      <dd>{lectureSeule ? 'lecture seule' : 'permise'}</dd>
    </dl>
    {#if lectureSeule}
      <p class="mt-2 text-secondaire text-muted-foreground">Sillage lit tout mais n'envoie rien à carnet : les propositions des invités restent gardées. Les réglages restent modifiables : ils sont à l'appli.</p>
    {/if}
  </section>
</div>

<p class="mt-6 flex items-center justify-between gap-3 text-secondaire text-muted-foreground">
  <Button variant="ghost" onclick={onversion} aria-haspopup="dialog" aria-label={`Nouveautés de la version ${session.version}`}>{NOM_APPLI} {session.version}</Button>
  <Button variant="outline" onclick={deconnecter}>Se déconnecter</Button>
</p>
