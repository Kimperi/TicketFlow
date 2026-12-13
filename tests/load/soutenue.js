// Charge SOUTENUE : des clients connectés consultent le plan des places et leurs réservations
// pendant plusieurs minutes. Sert à observer l'autoscaling horizontal (HPA) sur Kubernetes :
//   make k8s-charge                       (dans un autre terminal : kubectl -n ticketflow get hpa -w)
//   DEBIT=150 PLATEAU=5m make k8s-charge
//
// Le rush (rush.js) est trop bref pour un HPA, qui mesure le CPU moyen sur ~1 min.
// Chaque client a son propre seau de jetons à la gateway (clé = utilisateur) : avec COMPTES
// comptes, chacun reste sous la limite de débit, la charge atteint vraiment les services.
import http from 'k6/http'
import exec from 'k6/execution'
import { check, sleep } from 'k6'
import { Counter } from 'k6/metrics'
import { creerComptes } from './comptes.js'

const GATEWAY = __ENV.GATEWAY || 'http://localhost:8081'
const DEBIT = parseInt(__ENV.DEBIT || '100')          // itérations par seconde au plateau
const PLATEAU = __ENV.PLATEAU || '3m'
const NB_COMPTES = parseInt(__ENV.COMPTES || '60')

const limitees = new Counter('limitees_429')

export const options = {
  setupTimeout: '300s',
  scenarios: {
    soutenue: {
      executor: 'ramping-arrival-rate',
      startRate: 5, timeUnit: '1s',
      preAllocatedVUs: 50, maxVUs: 400,
      stages: [
        { target: DEBIT, duration: '30s' },   // montée
        { target: DEBIT, duration: PLATEAU },  // plateau
        { target: 0, duration: '30s' },       // descente
      ],
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<1000'],
  },
}
http.setResponseCallback(http.expectedStatuses(200, 429))

export function setup() {
  const evenements = http.get(`${GATEWAY}/api/evenements`)
  if (evenements.status !== 200 || evenements.json().length === 0) {
    throw new Error('Aucun événement : lancez `make seed` (ou scripts/seed.py --gateway …) avant')
  }
  const evenementId = evenements.json()[0].id

  const jetons = creerComptes(GATEWAY, `charge.${Date.now().toString(36)}`, NB_COMPTES)
  console.log(`${jetons.length} comptes, ${DEBIT} itérations/s pendant ${PLATEAU} (2 requêtes chacune)`)
  return { evenementId, jetons }
}

export default function (donnees) {
  const jeton = donnees.jetons[exec.scenario.iterationInTest % donnees.jetons.length]
  const auth = { headers: { Authorization: `Bearer ${jeton}` } }

  // gateway → catalogue → inventaire (gRPC)
  const plan = http.get(`${GATEWAY}/api/evenements/${donnees.evenementId}/places`, auth)
  // gateway → reservation → PostgreSQL
  const mes = http.get(`${GATEWAY}/api/mes-reservations`, auth)
  for (const r of [plan, mes]) {
    if (r.status === 429) limitees.add(1)
    else if (r.status !== 200) console.warn(`échec ${r.status} ${r.error || ''} ${r.request.url}`)
  }
  check(plan, { 'plan des places : 200': (r) => r.status === 200 || r.status === 429 })
  check(mes, { 'mes réservations : 200': (r) => r.status === 200 || r.status === 429 })
}
