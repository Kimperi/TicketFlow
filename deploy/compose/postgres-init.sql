-- Une base et un utilisateur PAR service (cours II.1 : une base de données par service).
-- Mots de passe de développement uniquement ; en production ils viennent de Secrets.
CREATE USER auth WITH PASSWORD 'auth';                 CREATE DATABASE auth OWNER auth;
CREATE USER catalogue WITH PASSWORD 'catalogue';       CREATE DATABASE catalogue OWNER catalogue;
CREATE USER inventaire WITH PASSWORD 'inventaire';     CREATE DATABASE inventaire OWNER inventaire;
CREATE USER reservation WITH PASSWORD 'reservation';   CREATE DATABASE reservation OWNER reservation;
CREATE USER paiement WITH PASSWORD 'paiement';         CREATE DATABASE paiement OWNER paiement;
CREATE USER notification WITH PASSWORD 'notification'; CREATE DATABASE notification OWNER notification;
