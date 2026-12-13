CREATE TABLE IF NOT EXISTS places (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    evenement_id    UUID NOT NULL,
    numero          INT NOT NULL,
    prix_centimes   BIGINT NOT NULL,
    statut          TEXT NOT NULL DEFAULT 'LIBRE' CHECK (statut IN ('LIBRE', 'BLOQUEE', 'VENDUE')),
    reservation_id  TEXT,
    expire_a        TIMESTAMPTZ,
    -- Jeton de clôture (cours V.2) : plus grand jeton etcd ayant modifié la place.
    -- Toute écriture portant un jeton plus petit est refusée.
    jeton_cloture   BIGINT NOT NULL DEFAULT 0,
    maj_a           TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (evenement_id, numero),
    -- Invariant : une place vendue ou bloquée appartient toujours à une réservation.
    CHECK ((statut = 'LIBRE') = (reservation_id IS NULL))
);
CREATE INDEX IF NOT EXISTS places_bloquees ON places (expire_a) WHERE statut = 'BLOQUEE';
