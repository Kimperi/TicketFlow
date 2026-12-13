// Création des comptes clients des tests de charge (partagé par rush.js et soutenue.js).
//
// L'inscription est limitée par adresse IP à la gateway (rate limiting) et le hachage argon2
// est volontairement coûteux : on inscrit par lots de 10 et on ne relance QUE les comptes
// refusés par un 429 (relancer tout le lot provoquerait des 409 « email déjà utilisé »).
import http from 'k6/http'
import { sleep } from 'k6'

export function creerComptes(gateway, prefixe, nombre) {
  const json = { headers: { 'Content-Type': 'application/json' }, responseCallback: http.expectedStatuses(201, 429) }
  const jetons = []
  let restants = Array.from({ length: nombre }, (_, i) => i)
  for (let essai = 0; restants.length > 0 && essai < 200; essai++) {
    const lot = restants.slice(0, 10)
    const reponses = http.batch(lot.map((i) => ['POST', `${gateway}/api/auth/inscription`, JSON.stringify({
      email: `${prefixe}.${i}@exemple.ma`, mot_de_passe: 'secret123', nom: `Client ${i}`,
    }), json]))
    const limites = lot.filter((_, k) => reponses[k].status === 429)
    reponses.forEach((r) => { if (r.status === 201) jetons.push(r.json('jeton')) })
    restants = limites.concat(restants.slice(lot.length))
    sleep(limites.length > 0 ? 1 : 0.5)
  }
  return jetons
}
