"""Fichier de certificats racines utilisé pour vérifier TLS."""

from __future__ import annotations

import os

import certifi

# Variables d'environnement désignant un fichier de certificats racines, par priorité.
CA_BUNDLE_ENV_VARS = ("SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE")


def ca_bundle() -> str:
    """Fichier de certificats racines utilisé pour vérifier TLS.

    Une variable de CA_BUNDLE_ENV_VARS pointant vers un fichier existant l'emporte ;
    sinon le bundle de certifi. Ne jamais laisser curl_cffi (≥ 0.17) choisir seul : à
    défaut de variable, il prend `ssl.get_default_verify_paths().cafile`, qui sur macOS
    est /private/etc/ssl/cert.pem, trop ancien pour la chaîne de Lexis (GlobalSign
    Root R46) : curl 60 sur toutes les requêtes.
    """
    for var in CA_BUNDLE_ENV_VARS:
        path = os.environ.get(var, "").strip()
        if path and os.path.isfile(path):
            return path
    return certifi.where()
