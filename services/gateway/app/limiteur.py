"""Limitation de débit par seau à jetons, partagée entre réplicas via Redis (cours V.3).

Chaque identité (utilisateur ou IP) possède un seau de `capacite` jetons, rempli à
`debit` jetons par seconde. Une requête consomme un jeton ; seau vide → HTTP 429.
Le script Lua s'exécute de façon atomique dans Redis : pas de condition de course
entre plusieurs réplicas de la gateway.
"""
import time

import redis.asyncio as redis

SCRIPT_SEAU = """
local cle = KEYS[1]
local capacite = tonumber(ARGV[1])
local debit = tonumber(ARGV[2])
local maintenant = tonumber(ARGV[3])
local etat = redis.call('HMGET', cle, 'jetons', 'ts')
local jetons = tonumber(etat[1]) or capacite
local ts = tonumber(etat[2]) or maintenant
jetons = math.min(capacite, jetons + (maintenant - ts) * debit)
local autorise = 0
if jetons >= 1 then
  jetons = jetons - 1
  autorise = 1
end
redis.call('HSET', cle, 'jetons', jetons, 'ts', maintenant)
redis.call('EXPIRE', cle, math.ceil(capacite / debit) + 1)
return {autorise, math.floor(jetons)}
"""


class Limiteur:
    def __init__(self, client: redis.Redis, capacite: int, debit: float):
        self.client = client
        self.capacite = capacite
        self.debit = debit
        self.script = client.register_script(SCRIPT_SEAU)

    async def consommer(self, identite: str) -> tuple[bool, int]:
        autorise, restant = await self.script(
            keys=[f"rl:{identite}"], args=[self.capacite, self.debit, time.time()])
        return bool(autorise), int(restant)
