import jwt

import app.main as auth


def test_jeton_contient_role_et_expire():
    jeton = auth.emettre_jeton({"id": "42", "email": "a@b.ma", "nom": "Amina", "role": "client"})
    charge = jwt.decode(jeton["jeton"], auth.JWT_SECRET, algorithms=["HS256"])
    assert charge["sub"] == "42" and charge["role"] == "client"
    assert charge["exp"] > charge["iat"]


def test_hachage_argon2():
    h = auth.hacheur.hash("secret123")
    assert h.startswith("$argon2id$")
    assert auth.hacheur.verify(h, "secret123")
