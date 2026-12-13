import { useEffect, useState } from 'react'
import { enregistrerSession, lireSession } from './api.js'
import Connexion from './pages/Connexion.jsx'
import Evenement from './pages/Evenement.jsx'
import Evenements from './pages/Evenements.jsx'
import MesBillets from './pages/MesBillets.jsx'
import Tableau from './pages/Tableau.jsx'

// Routage minimal par le fragment d'URL (#/evenements/…) : pas de dépendance supplémentaire.
function lireRoute() {
  const morceaux = (window.location.hash.replace(/^#\/?/, '') || 'evenements').split('/')
  return { page: morceaux[0], id: morceaux[1] }
}

export function aller(chemin) {
  window.location.hash = '#/' + chemin
}

export default function App() {
  const [route, setRoute] = useState(lireRoute())
  const [session, setSession] = useState(lireSession())

  useEffect(() => {
    const surChangement = () => setRoute(lireRoute())
    window.addEventListener('hashchange', surChangement)
    return () => window.removeEventListener('hashchange', surChangement)
  }, [])

  const connecter = (s) => {
    enregistrerSession(s)
    setSession(s)
  }
  const deconnecter = () => {
    enregistrerSession(null)
    setSession(null)
    aller('evenements')
  }

  let contenu
  if (route.page === 'connexion') contenu = <Connexion onConnecte={connecter} />
  else if (route.page === 'evenement') contenu = <Evenement id={route.id} session={session} />
  else if (route.page === 'billets') contenu = session ? <MesBillets session={session} /> : <Connexion onConnecte={connecter} />
  else if (route.page === 'tableau')
    contenu = session?.role === 'admin' ? <Tableau session={session} /> : <p className="vide">Réservé aux administrateurs.</p>
  else contenu = <Evenements />

  const actif = (p) => (route.page === p ? 'actif' : '')
  return (
    <>
      <header className="entete">
        <a className="logo" href="#/evenements">🎟️ TicketFlow</a>
        <nav>
          <a className={actif('evenements') || actif('evenement')} href="#/evenements">Événements</a>
          {session && <a className={actif('billets')} href="#/billets">Mes billets</a>}
          {session?.role === 'admin' && <a className={actif('tableau')} href="#/tableau">Tableau de bord</a>}
        </nav>
        <div className="compte">
          {session ? (
            <>
              <span>{session.nom}</span>
              <button className="lien" onClick={deconnecter}>Déconnexion</button>
            </>
          ) : (
            <a className="bouton petit" href="#/connexion">Connexion</a>
          )}
        </div>
      </header>
      <main>{contenu}</main>
      <footer>Mini-projet « Architectures et Services Distribués » · ENSA Fès</footer>
    </>
  )
}
