"""Transport HTTP vers l'API Lexis 360.

- `base` : interface `Transport` et construction des URL ;
- `curl` : `CurlCffiTransport`, l'implémentation (session curl_cffi, jeton, GET/POST) ;
- `policies` : délais, budget et nombre de tentatives par classe d'appel ;
- `attempts` : déroulé d'une requête (tentatives, attentes, journal, erreur finale) ;
- `curl_errors` : nature des erreurs curl (délai, certificat…) ;
- `responses` : statut HTTP → exception française, décodage JSON ;
- `caching` : lecture et écriture du cache disque autour d'une requête ;
- `certificates` : fichier de certificats racines.
"""

from lex360.transport.base import BASE_URL, Transport, build_url
from lex360.transport.curl import CurlCffiTransport

__all__ = ["BASE_URL", "CurlCffiTransport", "Transport", "build_url"]
