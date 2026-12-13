import { useEffect, useState } from 'react'
import { api, dh } from '../api.js'

// Tableau de bord temps réel : flux Server-Sent Events alimenté par le service analytics (Kafka).
export default function Tableau({ session }) {
  const [stats, setStats] = useState(null)
  const [connecte, setConnecte] = useState(false)
  const [info, setInfo] = useState(null)

  useEffect(() => {
    // EventSource ne permet pas d'en-tête Authorization : le jeton passe en paramètre.
    const source = new EventSource(`/api/stats/flux?jeton=${encodeURIComponent(session.jeton)}`)
    source.onopen = () => setConnecte(true)
    source.onerror = () => setConnecte(false)
    source.onmessage = (e) => setStats(JSON.parse(e.data))
    return () => source.close()
  }, [session.jeton])

  async function rejouer() {
    const r = await api('/admin/rejouer', { methode: 'POST' })
    setInfo(r.detail)
    setTimeout(() => setInfo(null), 5000)
  }

  const t = stats?.totaux
  return (
    <>
      <div className="titre-evenement">
        <h1>Tableau de bord</h1>
        <span className={`pastille ${connecte ? 'CONFIRMEE' : 'ANNULEE'}`}>
          {connecte ? '● temps réel' : '○ déconnecté'}
        </span>
      </div>
      {t && (
        <div className="indicateurs">
          <div className="carte indicateur"><span>Places vendues</span><strong>{t.places_vendues}</strong></div>
          <div className="carte indicateur"><span>Chiffre d'affaires</span><strong>{dh(t.chiffre_affaires_dh)}</strong></div>
          <div className="carte indicateur"><span>Paiements refusés</span><strong>{t.paiements_refuses}</strong></div>
          <div className="carte indicateur"><span>Annulations</span><strong>{t.annulations}</strong></div>
          <div className="carte indicateur"><span>Remboursements</span><strong>{t.remboursements}</strong></div>
          <div className="carte indicateur"><span>Retard Kafka (lag)</span><strong>{stats.lag_kafka}</strong></div>
        </div>
      )}
      <section className="carte">
        <table className="tableau">
          <thead>
            <tr>
              <th>Événement</th><th>Remplissage</th><th>Vendues</th><th>Réservations</th>
              <th>Refusés</th><th>Annulées</th><th>CA</th>
            </tr>
          </thead>
          <tbody>
            {stats?.evenements.map((e) => (
              <tr key={e.evenement_id}>
                <td>{e.nom}</td>
                <td>
                  <div className="jauge"><div style={{ width: `${Math.min(100, e.taux_remplissage * 100)}%` }} /></div>
                  <span className="discret">{Math.round(e.taux_remplissage * 100)} %</span>
                </td>
                <td>{e.places_vendues} / {e.capacite}</td>
                <td>{e.reservations}</td>
                <td>{e.paiements_refuses}</td>
                <td>{e.annulations}</td>
                <td>{dh(e.chiffre_affaires_dh)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!stats && <p className="vide">Connexion au flux…</p>}
      </section>
      <section className="carte rejouer">
        <div>
          <strong>Relire le journal Kafka</strong>
          <p className="discret">
            Efface les statistiques et les recalcule en relisant tous les événements depuis l'offset 0.
            Impossible avec RabbitMQ, où un message lu est supprimé.
          </p>
        </div>
        <button className="bouton secondaire" onClick={rejouer}>Rejouer</button>
      </section>
      {info && <p className="alerte succes">{info}</p>}
    </>
  )
}
