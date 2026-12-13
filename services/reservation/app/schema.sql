CREATE TABLE IF NOT EXISTS reservations (
    id                TEXT PRIMARY KEY,
    utilisateur_id    TEXT NOT NULL,
    email             TEXT NOT NULL,
    nom               TEXT NOT NULL DEFAULT '',
    evenement_id      UUID NOT NULL,
    numero_place      INT NOT NULL,
    montant_centimes  BIGINT NOT NULL,
    statut            TEXT NOT NULL CHECK (statut IN ('EN_ATTENTE_PAIEMENT', 'CONFIRMEE', 'ANNULEE')),
    raison            TEXT,
    expire_a          TIMESTAMPTZ NOT NULL,
    cree_a            TIMESTAMPTZ NOT NULL DEFAULT now(),
    maj_a             TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS reservations_par_utilisateur ON reservations (utilisateur_id, cree_a DESC);
CREATE INDEX IF NOT EXISTS reservations_en_attente ON reservations (expire_a) WHERE statut = 'EN_ATTENTE_PAIEMENT';
-- Dernier filet de sécurité : au plus UNE réservation confirmée par place.
CREATE UNIQUE INDEX IF NOT EXISTS une_confirmation_par_place
    ON reservations (evenement_id, numero_place) WHERE statut = 'CONFIRMEE';

-- Clés d'idempotence (cours II.1 et III.2) : rejouer un POST avec la même clé
-- renvoie la même réponse au lieu de créer une deuxième réservation.
CREATE TABLE IF NOT EXISTS cles_idempotence (
    utilisateur_id  TEXT NOT NULL,
    cle             TEXT NOT NULL,
    empreinte       TEXT NOT NULL,   -- SHA-256 du corps : même clé + autre corps = erreur 422
    code            INT,             -- NULL tant que la requête est en cours
    reponse         JSONB,
    cree_a          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (utilisateur_id, cle)
);
