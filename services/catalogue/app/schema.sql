CREATE TABLE IF NOT EXISTS evenements (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    nom             TEXT NOT NULL,
    lieu            TEXT NOT NULL,
    date_evenement  TIMESTAMPTZ NOT NULL,
    prix_centimes   BIGINT NOT NULL CHECK (prix_centimes >= 0),
    nombre_places   INT NOT NULL CHECK (nombre_places BETWEEN 1 AND 50000),
    description     TEXT NOT NULL DEFAULT '',
    cree_a          TIMESTAMPTZ NOT NULL DEFAULT now()
);
