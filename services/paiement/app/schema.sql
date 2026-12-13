CREATE TABLE IF NOT EXISTS paiements (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    -- UNIQUE : idempotence « naturelle », un seul paiement par réservation.
    reservation_id    TEXT NOT NULL UNIQUE,
    evenement_id      UUID NOT NULL,
    montant_centimes  BIGINT NOT NULL,
    statut            TEXT NOT NULL CHECK (statut IN ('ACCEPTE', 'REFUSE', 'REMBOURSE')),
    raison            TEXT,
    cree_a            TIMESTAMPTZ NOT NULL DEFAULT now(),
    maj_a             TIMESTAMPTZ NOT NULL DEFAULT now()
);
