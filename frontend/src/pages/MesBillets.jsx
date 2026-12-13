import { useEffect, useState } from 'react'
import { api, dh } from '../api.js'

const STATUTS = { EN_ATTENTE_PAIEMENT: 'Paiement en cours', CONFIRMEE: 'Confirmée', ANNULEE: 'Annulée' }

export default function MesBillets({ session }) {
  const [reservations, setReservations] = useState(null)
  const [erreur, setErreur] = useState(null)

  useEffect(() => {
    const charger = () => api('/mes-reservations').then(setReservations).catch((e) => setErreur(e.message))
    charger()
    const t = setInterval(charger, 3000)
    return () => clearInterval(t)
  }, [])

  if (erreur) return <p className="alerte erreur">{erreur}</p>
  if (!reservations) return <p className="vide">Chargement…</p>

  return (
    <>
      <h1>Mes billets</h1>
      {!reservations.length && <p className="vide">Aucune réservation. <a href="#/evenements">Voir les événements</a></p>}
      <div className="liste">
        {reservations.map((r) => (
          <div key={r.reservation_id} className="carte ligne-billet">
            <div>
              <strong>Place {r.numero_place}</strong> · {dh(r.montant_dh)}
              <div className="discret">
                Réservée le {new Date(r.cree_a).toLocaleString('fr-FR')} · <a href={`#/evenement/${r.evenement_id}`}>événement</a>
              </div>
              {r.raison && <div className="discret">{r.raison}</div>}
            </div>
            <div className="droite">
              <span className={`pastille ${r.statut}`}>{STATUTS[r.statut]}</span>
              {r.statut === 'CONFIRMEE' && (
                <a className="bouton petit" target="_blank" rel="noreferrer"
                  href={`/api/billets/${r.reservation_id}?jeton=${encodeURIComponent(session.jeton)}`}>
                  Billet PDF
                </a>
              )}
            </div>
          </div>
        ))}
      </div>
    </>
  )
}
