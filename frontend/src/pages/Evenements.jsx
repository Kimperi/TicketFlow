import { useEffect, useState } from 'react'
import { api, dateLocale, dh } from '../api.js'

export default function Evenements() {
  const [evenements, setEvenements] = useState(null)
  const [erreur, setErreur] = useState(null)

  useEffect(() => {
    api('/evenements').then(setEvenements).catch((e) => setErreur(e.message))
  }, [])

  if (erreur) return <p className="alerte erreur">{erreur}</p>
  if (!evenements) return <p className="vide">Chargement…</p>
  if (!evenements.length) return <p className="vide">Aucun événement pour le moment.</p>

  return (
    <>
      <h1>Événements à venir</h1>
      <div className="grille-cartes">
        {evenements.map((e) => (
          <a key={e.id} className="carte evenement" href={`#/evenement/${e.id}`}>
            <h2>{e.nom}</h2>
            <p className="lieu">📍 {e.lieu}</p>
            <p>🗓️ {dateLocale(e.date_evenement)}</p>
            <div className="pied-carte">
              <span className="prix">{dh(e.prix_dh)}</span>
              <span className="discret">{e.nombre_places} places</span>
            </div>
          </a>
        ))}
      </div>
    </>
  )
}
