# frontend

Interface web en **React 18** (Vite 5), servie par nginx (non root, port 8080) ; toutes les requêtes
passent par la gateway (`/api`).

| Page | Rôle |
|---|---|
| Événements | liste des événements (catalogue) |
| Événement | plan des places en couleur (libre, bloquée, vendue) et réservation d'une place |
| Mes billets | réservations de l'utilisateur, état de la saga, téléchargement du billet PDF |
| Connexion | inscription et connexion (JWT conservé dans le navigateur) |
| Tableau de bord (admin) | statistiques analytics **en direct** (Server-Sent Events) et carte « Relire le journal Kafka » |

`EventSource` ne permet pas d'en-tête `Authorization` : pour le flux SSE, le jeton passe en paramètre
`jeton`, que la gateway lit puis retire avant de relayer la requête.

Développement : `npm ci && npm run dev` (proxy `/api` vers http://localhost:8080). Avec Docker
Compose : http://localhost:3000.
