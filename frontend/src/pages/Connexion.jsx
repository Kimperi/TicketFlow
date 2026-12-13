import { useState } from 'react'
import { api } from '../api.js'
import { aller } from '../App.jsx'

export default function Connexion({ onConnecte }) {
  const [mode, setMode] = useState('connexion')
  const [form, setForm] = useState({ email: '', mot_de_passe: '', nom: '' })
  const [erreur, setErreur] = useState(null)
  const [envoi, setEnvoi] = useState(false)

  const champ = (nom) => ({ value: form[nom], onChange: (e) => setForm({ ...form, [nom]: e.target.value }) })

  async function soumettre(e) {
    e.preventDefault()
    setErreur(null)
    setEnvoi(true)
    try {
      const corps = mode === 'inscription' ? form : { email: form.email, mot_de_passe: form.mot_de_passe }
      const r = await api(`/auth/${mode}`, { methode: 'POST', corps })
      onConnecte({ jeton: r.jeton, role: r.role, nom: r.nom, email: form.email })
      aller('evenements')
    } catch (err) {
      setErreur(err.message)
    } finally {
      setEnvoi(false)
    }
  }

  return (
    <section className="carte formulaire">
      <div className="onglets">
        <button className={mode === 'connexion' ? 'actif' : ''} onClick={() => setMode('connexion')}>Connexion</button>
        <button className={mode === 'inscription' ? 'actif' : ''} onClick={() => setMode('inscription')}>Inscription</button>
      </div>
      <form onSubmit={soumettre}>
        {mode === 'inscription' && (
          <label>Nom<input required {...champ('nom')} autoComplete="name" /></label>
        )}
        <label>Email<input required type="email" {...champ('email')} autoComplete="email" /></label>
        <label>
          Mot de passe
          <input required type="password" minLength={6} {...champ('mot_de_passe')}
            autoComplete={mode === 'inscription' ? 'new-password' : 'current-password'} />
        </label>
        {erreur && <p className="alerte erreur">{erreur}</p>}
        <button className="bouton" disabled={envoi}>{mode === 'connexion' ? 'Se connecter' : 'Créer mon compte'}</button>
      </form>
      <p className="astuce">
        Démo : <code>admin@ticketflow.ma</code> / <code>admin123</code>. Un email contenant <code>+refus</code> simule
        une carte refusée.
      </p>
    </section>
  )
}
