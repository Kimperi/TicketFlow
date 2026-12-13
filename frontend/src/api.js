// Client de l'API TicketFlow : tout passe par la gateway (/api).
const BASE = '/api'
const CLE_SESSION = 'ticketflow.session'

export function lireSession() {
  try {
    return JSON.parse(localStorage.getItem(CLE_SESSION))
  } catch {
    return null
  }
}

export function enregistrerSession(session) {
  try {
    if (session) localStorage.setItem(CLE_SESSION, JSON.stringify(session))
    else localStorage.removeItem(CLE_SESSION)
  } catch {
    /* stockage indisponible (navigation privée) : la session vit en mémoire */
  }
}

export class ErreurApi extends Error {
  constructor(statut, detail) {
    super(detail || `Erreur ${statut}`)
    this.statut = statut
  }
}

export async function api(chemin, { methode = 'GET', corps, entetes = {}, jeton } = {}) {
  const session = lireSession()
  const auth = jeton || session?.jeton
  const reponse = await fetch(BASE + chemin, {
    method: methode,
    headers: {
      ...(corps ? { 'Content-Type': 'application/json' } : {}),
      ...(auth ? { Authorization: `Bearer ${auth}` } : {}),
      ...entetes,
    },
    body: corps ? JSON.stringify(corps) : undefined,
  })
  const texte = await reponse.text()
  const donnees = texte ? JSON.parse(texte) : null
  if (!reponse.ok) {
    const detail = typeof donnees?.detail === 'string' ? donnees.detail : null
    throw new ErreurApi(reponse.status, detail)
  }
  return donnees
}

// Identifiant unique pour l'en-tête Idempotency-Key. crypto.randomUUID n'existe qu'en HTTPS :
// on se replie sur getRandomValues, disponible partout.
export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const o = crypto.getRandomValues(new Uint8Array(16))
  o[6] = (o[6] & 0x0f) | 0x40
  o[8] = (o[8] & 0x3f) | 0x80
  const h = [...o].map((b) => b.toString(16).padStart(2, '0')).join('')
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`
}

export const dh = (montant) =>
  new Intl.NumberFormat('fr-MA', { minimumFractionDigits: 0, maximumFractionDigits: 2 }).format(montant) + ' DH'

export const dateLocale = (iso) =>
  new Date(iso).toLocaleString('fr-FR', {
    weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit',
    timeZone: 'Africa/Casablanca',
  })
