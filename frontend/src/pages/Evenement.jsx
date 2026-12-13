import { useCallback, useEffect, useRef, useState } from 'react'
import { api, dateLocale, dh, lireSession, uuid } from '../api.js'

const LIBELLES = { LIBRE: 'Libre', BLOQUEE: 'Bloquée', VENDUE: 'Vendue' }

function CompteARebours({ jusqua }) {
  const [reste, setReste] = useState(0)
  useEffect(() => {
    const maj = () => setReste(Math.max(0, Math.round((new Date(jusqua) - Date.now()) / 1000)))
    maj()
    const t = setInterval(maj, 1000)
    return () => clearInterval(t)
  }, [jusqua])
  const m = String(Math.floor(reste / 60)).padStart(2, '0')
  const s = String(reste % 60).padStart(2, '0')
  return <span className="chrono">{m}:{s}</span>
}

export default function Evenement({ id, session }) {
  const [evenement, setEvenement] = useState(null)
  const [plan, setPlan] = useState(null)
  const [choix, setChoix] = useState(null)
  const [message, setMessage] = useState(null)
  const [suivi, setSuivi] = useState(null)       // réservation en cours de suivi
  const [envoi, setEnvoi] = useState(false)
  const cle = useRef(null)                         // Idempotency-Key de la tentative en cours

  const chargerPlan = useCallback(() => {
    api(`/evenements/${id}/places`).then(setPlan).catch((e) => setMessage({ type: 'erreur', texte: e.message }))
  }, [id])

  useEffect(() => {
    api(`/evenements/${id}`).then(setEvenement).catch((e) => setMessage({ type: 'erreur', texte: e.message }))
    chargerPlan()
    const t = setInterval(chargerPlan, 2000)
    return () => clearInterval(t)
  }, [id, chargerPlan])

  // Suivi asynchrone de la saga : on interroge la réservation jusqu'à son état final.
  useEffect(() => {
    if (!suivi || suivi.statut !== 'EN_ATTENTE_PAIEMENT') return
    const t = setInterval(async () => {
      try {
        const r = await api(`/reservations/${suivi.reservation_id}`)
        setSuivi(r)
        if (r.statut !== 'EN_ATTENTE_PAIEMENT') chargerPlan()
      } catch {
        /* nouvelle tentative au prochain tour */
      }
    }, 1000)
    return () => clearInterval(t)
  }, [suivi, chargerPlan])

  function choisir(place) {
    if (place.statut !== 'LIBRE' || suivi?.statut === 'EN_ATTENTE_PAIEMENT') return
    setChoix(place.numero)
    setMessage(null)
    cle.current = uuid() // nouvelle tentative = nouvelle clé
  }

  async function reserver() {
    if (!lireSession()) {
      window.location.hash = '#/connexion'
      return
    }
    setEnvoi(true)
    setMessage(null)
    try {
      // En cas de nouvel essai (réseau coupé, 503), on renvoie la MÊME clé :
      // le serveur ne créera jamais deux réservations pour cette tentative.
      const r = await api('/reservations', {
        methode: 'POST',
        corps: { evenement_id: id, numero_place: choix },
        entetes: { 'Idempotency-Key': cle.current },
      })
      setSuivi(r)
      setChoix(null)
      chargerPlan()
    } catch (e) {
      const textes = {
        409: `La place ${choix} vient d'être prise. Choisissez-en une autre.`,
        429: 'Trop de requêtes : patientez une seconde et réessayez.',
        503: 'Service momentanément indisponible. Réessayez (votre demande ne sera pas dupliquée).',
      }
      setMessage({ type: 'erreur', texte: textes[e.statut] || e.message, reessayer: e.statut === 503 })
      if (e.statut === 409) {
        setChoix(null)
        chargerPlan()
      }
    } finally {
      setEnvoi(false)
    }
  }

  if (!evenement) return <p className="vide">{message?.texte || 'Chargement…'}</p>
  const libres = plan?.places.filter((p) => p.statut === 'LIBRE').length ?? 0

  return (
    <>
      <a href="#/evenements" className="retour">← Tous les événements</a>
      <div className="titre-evenement">
        <div>
          <h1>{evenement.nom}</h1>
          <p className="discret">📍 {evenement.lieu} · 🗓️ {dateLocale(evenement.date_evenement)}</p>
        </div>
        <div className="prix grand">{dh(evenement.prix_dh)}</div>
      </div>

      {plan?.disponibilite_approximative && (
        <p className="alerte avertissement">
          Mode dégradé : l'inventaire ne répond pas, ce plan vient du cache et peut être en retard.
        </p>
      )}

      {suivi && (
        <div className={`carte suivi ${suivi.statut}`}>
          {suivi.statut === 'EN_ATTENTE_PAIEMENT' && (
            <>
              <strong>Place {suivi.numero_place} bloquée pour vous</strong>
              <span>Paiement en cours… la place est gardée encore <CompteARebours jusqua={suivi.expire_a} /></span>
            </>
          )}
          {suivi.statut === 'CONFIRMEE' && (
            <>
              <strong>✅ Réservation confirmée : place {suivi.numero_place}</strong>
              <span>Votre billet a été envoyé par email. <a href="#/billets">Voir mes billets</a></span>
            </>
          )}
          {suivi.statut === 'ANNULEE' && (
            <>
              <strong>❌ Réservation annulée</strong>
              <span>{suivi.raison}. La place a été libérée.</span>
            </>
          )}
        </div>
      )}

      <section className="carte">
        <div className="barre-plan">
          <h2>Plan de la salle</h2>
          <span className="discret">{libres} place(s) libre(s) sur {plan?.places.length ?? '…'}</span>
        </div>
        <div className="scene">SCÈNE / TERRAIN</div>
        <div className="plan">
          {plan?.places.map((p) => (
            <button
              key={p.numero}
              className={`siege ${p.statut} ${choix === p.numero ? 'choisi' : ''}`}
              title={`Place ${p.numero} – ${LIBELLES[p.statut]}`}
              onClick={() => choisir(p)}
              disabled={p.statut !== 'LIBRE'}
            >
              {p.numero}
            </button>
          ))}
        </div>
        <div className="legende">
          <span><i className="siege LIBRE" /> Libre</span>
          <span><i className="siege BLOQUEE" /> Bloquée</span>
          <span><i className="siege VENDUE" /> Vendue</span>
          <span><i className="siege LIBRE choisi" /> Votre choix</span>
        </div>
        {message && (
          <p className={`alerte ${message.type}`}>
            {message.texte}{' '}
            {message.reessayer && <button className="lien" onClick={reserver}>Réessayer</button>}
          </p>
        )}
        {choix && (
          <div className="action">
            <span>Place <strong>{choix}</strong> · {dh(evenement.prix_dh)}</span>
            <button className="bouton" onClick={reserver} disabled={envoi}>
              {envoi ? 'Réservation…' : session ? 'Réserver cette place' : 'Se connecter pour réserver'}
            </button>
          </div>
        )}
      </section>
    </>
  )
}
