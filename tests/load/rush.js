// Test de charge « ouverture des ventes » : VUS utilisateurs se ruent sur PLACES places en DUREE.
// Lancement : make rush   (ou VUS=500 PLACES=50 DUREE=30s make rush)
//
// Les arrivées sont étalées à débit constant (VUS sur DUREE, exécuteur « constant-arrival-rate ») :
// c'est le modèle « système ouvert » d'une vraie ouverture de billetterie, où les clients
// arrivent sans attendre que les précédents aient fini.
//
// Chaque utilisateur virtuel :
//   1. lit le plan des places,
//   2. tente de réserver une place libre au hasard (avec une Idempotency-Key),
//   3. recommence (jusqu'à 6 fois) si la place vient d'être prise (409) ou s'il est limité (429).
// À la fin, `make verifier` contrôle en base qu'AUCUNE place n'a été vendue deux fois.
import http from 'k6/http'
import exec from 'k6/execution'
import { check, sleep } from 'k6'
import { Counter, Trend } from 'k6/metrics'
import { creerComptes } from './comptes.js'

const GATEWAY = __ENV.GATEWAY || 'http://localhost:8080'
const VUS = parseInt(__ENV.VUS || '2000')
const PLACES = parseInt(__ENV.PLACES || '100')
const DUREE = __ENV.DUREE || '60s'
const NB_COMPTES = Math.min(VUS, parseInt(__ENV.COMPTES || '200'))

const reussies = new Counter('reservations_reussies')
const conflits = new Counter('conflits_409')
const limitees = new Counter('limitees_429')
const indisponibles = new Counter('indisponibles_503')
const complet = new Counter('salle_complete')
const dureeReservation = new Trend('duree_post_reservation', true)

export const options = {
  setupTimeout: '300s',
  scenarios: {
    rush: {
      executor: 'constant-arrival-rate',
      rate: VUS, timeUnit: DUREE, duration: DUREE,          // VUS arrivées réparties sur DUREE
      preAllocatedVUs: Math.min(VUS, 300), maxVUs: VUS,
    },
  },
  thresholds: {
    // Les 409/429 sont des réponses NORMALES sous forte concurrence : pas des erreurs.
    http_req_failed: ['rate<0.01'],
    duree_post_reservation: ['p(95)<2000'],
  },
}
http.setResponseCallback(http.expectedStatuses(200, 201, 202, 409, 429))

const json = { headers: { 'Content-Type': 'application/json' } }

function uuid() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0
    return (c === 'x' ? r : (r & 0x3) | 0x8).toString(16)
  })
}

export function setup() {
  const connexion = http.post(`${GATEWAY}/api/auth/connexion`,
    JSON.stringify({ email: 'admin@ticketflow.ma', mot_de_passe: 'admin123' }), json)
  if (connexion.status !== 200) throw new Error('Admin introuvable : lancez `make seed` avant `make rush`')
  const admin = { headers: { ...json.headers, Authorization: `Bearer ${connexion.json('jeton')}` } }

  const nom = `Rush k6 ${new Date().toISOString().slice(0, 19)}`
  const evenement = http.post(`${GATEWAY}/api/evenements`, JSON.stringify({
    nom, lieu: 'Complexe sportif de Fès', date_evenement: '2027-05-01T20:00:00Z', prix_dh: 50, nombre_places: PLACES,
  }), admin)
  if (evenement.status !== 201) throw new Error(`Création de l'événement impossible : ${evenement.status}`)
  const evenementId = evenement.json('id')

  // Attendre que l'inventaire ait créé les places (asynchrone) : un 404 est ici attendu.
  const attente = { responseCallback: http.expectedStatuses(200, 404, 503) }
  for (let i = 0; i < 60; i++) {
    if (http.get(`${GATEWAY}/api/evenements/${evenementId}/places`, attente).status === 200) break
    sleep(0.5)
  }

  const jetons = creerComptes(GATEWAY, `rush.${evenementId.slice(0, 8)}`, NB_COMPTES)
  console.log(`Événement « ${nom} » (${PLACES} places), ${jetons.length} comptes, ${VUS} clients sur ${DUREE}`)
  return { evenementId, jetons }
}

export default function (donnees) {
  const jeton = donnees.jetons[exec.scenario.iterationInTest % donnees.jetons.length]
  const auth = { headers: { ...json.headers, Authorization: `Bearer ${jeton}` } }

  for (let tentative = 0; tentative < 6; tentative++) {
    const plan = http.get(`${GATEWAY}/api/evenements/${donnees.evenementId}/places`, auth)
    if (plan.status === 429) { limitees.add(1); sleep(0.2 + Math.random() * 0.5); continue }
    if (plan.status !== 200) { sleep(0.5); continue }
    const libres = plan.json('places').filter((p) => p.statut === 'LIBRE')
    if (libres.length === 0) { complet.add(1); return }

    const numero = libres[Math.floor(Math.random() * libres.length)].numero
    const r = http.post(`${GATEWAY}/api/reservations`,
      JSON.stringify({ evenement_id: donnees.evenementId, numero_place: numero }),
      { headers: { ...auth.headers, 'Idempotency-Key': uuid() } })
    dureeReservation.add(r.timings.duration)
    check(r, { 'réponse attendue (202/409/429/503)': (x) => [202, 409, 429, 503].includes(x.status) })

    if (r.status === 202) { reussies.add(1); return }
    if (r.status === 409) conflits.add(1)
    else if (r.status === 429) limitees.add(1)
    else if (r.status === 503) indisponibles.add(1)
    sleep(Math.random() * 0.3)   // gigue avant de réessayer
  }
}
