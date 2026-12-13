CREATE TABLE IF NOT EXISTS utilisateurs (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email         TEXT NOT NULL UNIQUE,
    nom           TEXT NOT NULL,
    mot_de_passe  TEXT NOT NULL,          -- haché avec argon2
    role          TEXT NOT NULL DEFAULT 'client' CHECK (role IN ('client', 'admin')),
    cree_a        TIMESTAMPTZ NOT NULL DEFAULT now()
);
