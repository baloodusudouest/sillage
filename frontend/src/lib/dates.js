// Les dates d'un chemin, telles qu'on les lit : « 15 juin 2019 », « 15 – 16 juin 2019 », « 28 juin – 3 juil. 2019 ».
// Les jours et les mois viennent de dates.ts (socle 0.17.0 : « 20 déc. 2026 ») ; ici on ne fait que réunir deux jours en
// une période. Jamais de date au format machine à l'écran.
import { dateCourte } from './dates.ts'

export const dateLongue = (iso) => dateCourte(iso)

// « 28 juin 2019 » → { jour: '28', reste: 'juin 2019', mois: 'juin', annee: '2019' }
function morceaux(iso) {
  const t = dateCourte(iso)
  const m = /^(\d+) (\S+) (\d{4})$/.exec(t)
  return m ? { texte: t, jour: m[1], mois: m[2], annee: m[3] } : { texte: t, jour: '', mois: '', annee: '' }
}

export function periode(debut, fin) {
  if (!debut) return ''
  if (!fin || debut === fin) return dateCourte(debut)
  const a = morceaux(debut), b = morceaux(fin)
  if (!a.jour || !b.jour) return `${a.texte} – ${b.texte}`.trim()
  if (a.annee !== b.annee) return `${a.texte} – ${b.texte}`
  if (a.mois !== b.mois) return `${a.jour} ${a.mois} – ${b.texte}`
  return `${a.jour} – ${b.texte}`
}

// 0.14 : pour un scan daté par estimation (vers = la marge, nombre ou null), l'âge l'est aussi : « vers 5 ans »
export const ageDit = (age, vers = null) =>
  age == null ? '' : vers != null ? (age <= 1 ? 'vers 1 an' : `vers ${age} ans`) : age === 0 ? 'avant 1 an' : age === 1 ? 'à 1 an' : `à ${age} ans`

// 0.9 : ce qu'on lit d'une étape : « 1998 » pour des scans réunis par année, sinon ses dates
export const quandDit = (e) => e.quand || periode(e.debut, e.fin)
export const foisDit = (e) => (e.fois > 1 ? ` · ${e.fois} fois` : '')
