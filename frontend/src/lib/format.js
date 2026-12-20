// Petites mises en forme communes aux écrans de Sillage.
// Une aide de réglage : majuscule au début, point à la fin (0.37.0 ; le serveur peut déjà l'écrire ainsi).
export function phrase(texte) {
  const t = String(texte || '').trim()
  if (!t) return ''
  const m = t[0].toLocaleUpperCase('fr') + t.slice(1)
  return /[.!?…»)]$/.test(m) ? m : m + '.'
}
