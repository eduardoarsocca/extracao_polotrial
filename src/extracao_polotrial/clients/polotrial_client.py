"""
Camada de Integração de Dados: Responsável exclusivamente por conversar com sistemas externos (HTTP, Autenticação, APIs, etc). Não deve conter regras de negócio, apenas integração com sistemas externos.
"""

from __future__ import annotations
import logging
import time
import unicodedata
from typing import Any, Dict, Optional
from urllib.parse import urljoin
import requests
import os
logger = logging.getLogger(__name__)

class PoloTrialClient:
    
    
    def __init__(self, base_url: str, username: str, password: str, timeout: int = 30):
        """
        Initializes the PoloTrialClient with the provided base URL, username, password, and timeout.
        """
        self.base_url = base_url.rstrip("/") + "/"
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "application/json",
            "Content-Type": "application/json"
        })
        self._authed = False
    
    def _login(self) -> None:
        """ Logs in to the PoloTrial service using the provided username and password.
        
        Args:
            None
        Raises:
            RuntimeError: If the login fails or the 'userId' cookie is not found in the response.
        Returns:
            None
        """
        session_url = urljoin(self.base_url, "sessions")
        payload = {
            "nome" : self.username,
            "password" : self.password
        }
        
        login_headers = {
            "Content-Type": "application/json"
        }
        
        polotrial_requests = self.session.post(session_url, json=payload, headers=login_headers, timeout=self.timeout)
        if polotrial_requests.status_code not in (200, 201):
            raise RuntimeError(f"Failed to login to PoloTrial. Status code: {polotrial_requests.status_code}, Response: {polotrial_requests.text}")
        
        if not self.session.cookies.get("userId"):
            raise RuntimeError("Login failed: 'userId' cookie not found in the response.")
        
        self._authed = True
        logger.info("Successfully logged in to PoloTrial.")
        
        #Extraindo o userid e armazenando em uma variável de ambiente
        user_id = self.session.cookies.get("userId")
        endpoint_header = user_id
        
        logger.info("User ID extracted and stored in environment variable 'POLOTRIAL_USER_ID' = %s.", endpoint_header)

    def _requests(self, method: str, path:str, *, params=None, json=None, max_retries: int = 3) -> requests.Response:
        """Sends an HTTP request to the PoloTrial service with retry logic.

        Args:
            method (str): HTTP method (GET, POST, etc.)
            path (str): API endpoint path
            params (_type_, optional): Query parameters. Defaults to None.
            json (_type_, optional): JSON body. Defaults to None.
            max_retries (int, optional): Maximum number of retries on timeout. Defaults to 3.

        Returns:
            requests.Response: Response from the API
        """
        if not self._authed:
            self._login()
        
        url = urljoin(self.base_url, path.lstrip("/"))
        
        # Retry logic for timeouts
        for attempt in range(max_retries):
            try:
                polotrial_response = self.session.request(
                    method,
                    url,
                    params = params,
                    json = json,
                    timeout = self.timeout
                )
                
                # If sessions expired, re-authenticate and retry once
                if polotrial_response.status_code in (401, 403):
                    logger.warning("Polotrial: auth failed(%s). Retrying login once...", polotrial_response.status_code)
                    self._authed = False
                    self._login()
                    polotrial_response = self.session.request(
                        method,
                        url,
                        params = params, 
                        json = json,
                        timeout = self.timeout
                    )
                return polotrial_response
                
            except requests.exceptions.Timeout:
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt  # Backoff exponencial: 1s, 2s, 4s
                    logger.warning(f"Request timeout on attempt {attempt + 1}/{max_retries}. Retrying in {wait_time}s...")
                    time.sleep(wait_time)
                else:
                    logger.error(f"Request timeout after {max_retries} attempts.")
                    raise
    
    def get_protocolos(self) -> list[Dict[str, Any]]:
        """Fetch active protocolos from the Polotrial API.

        Returns:
            list[Dict[str, Any]]: List of active protocolos.
        """
        protocolos_ativos = [
            "9264", #Aguardando Close Out
            "784", #Centro Backup
            "9157", # Centro on Hold
            # "296", #Concluído
            "9232", #Em andamento
            "9187", #Encerrado
            "831", # Estudo em "On Hold"
            "807", # Recrutamento fechado
            "711", # Recrutamento Finalizado
            "39", # Recrutamento aberto
            "55", # Visita de seguimento
            
        ]
        protocolos_data = []
        
        for co_status in protocolos_ativos:
            try:
                response = self._requests(
                    method="GET",
                    path="/protocolo",
                    params = {
                        "nested": "true",
                        "status_protocolo": co_status
                    }
                )
                if response.status_code == 200:
                    # Verificar se há conteúdo na resposta
                    if not response.text or response.text.strip() == "":
                        logger.warning(f"Empty response for status {co_status}.")
                        continue
                    
                    try:
                        data = response.json()
                        logger.info(f"Successfully fetched data for status {co_status}.")
                        
                        # Tratar tanto dict quanto list
                        if isinstance(data, dict):
                            protocolos_data.append(data)
                        elif isinstance(data, list):
                            protocolos_data.extend(data)
                        else:
                            logger.warning(f"Unexpected response format for status {co_status}")
                    except ValueError as json_err:
                        logger.warning(f"Invalid JSON for status {co_status}. Response text: '{response.text[:200]}'")
                else:
                    logger.warning(f"Failed to fetch data for status {co_status}. Status code: {response.status_code}, Response: {response.text}")
            except Exception as e:
                logger.error(f"Error fetching status {co_status}: {e}")
        return protocolos_data      
    
    def get_participantes(self, co_protocolos: Optional[list[str]] = None, limit: int = 500) -> list[Dict[str, Any]]:
        """Fetches the list of participants from the PoloTrial service with pagination.

        Args:
            co_protocolos (Optional[list[str]], optional): List of protocol IDs to filter participants. 
                If None, fetches all participants. Defaults to None.
            limit (int, optional): Number of records per request. Defaults to 500.

        Returns:
            list[Dict[str, Any]]: A list of participant data.
        """
        all_data = []
        
        # Se foi fornecida uma lista de protocolos, buscar para cada um
        if co_protocolos:
            logger.info(f"Fetching participants for {len(co_protocolos)} protocols")
            
            for idx, co_protocolo in enumerate(co_protocolos, 1):
                logger.info(f"Processing protocol {idx}/{len(co_protocolos)}: {co_protocolo}")
                protocol_data = self._fetch_participants_paginated(
                    co_protocolo=co_protocolo,
                    limit=limit
                )
                all_data.extend(protocol_data)
                logger.info(f"Protocol {co_protocolo}: {len(protocol_data)} participants. Total so far: {len(all_data)}")
        else:
            # Buscar todos os participantes sem filtro
            all_data = self._fetch_participants_paginated(limit=limit)
        
        return all_data
    
    def _fetch_participants_paginated(self, co_protocolo: Optional[str] = None, limit: int = 500) -> list[Dict[str, Any]]:
        """Internal method to fetch participants with pagination.

        Args:
            co_protocolo (Optional[str], optional): Protocol ID to filter. Defaults to None.
            limit (int, optional): Number of records per request. Defaults to 500.

        Returns:
            list[Dict[str, Any]]: List of participant data.
        """
        all_data = []
        offset = 0
        page = 1
        
        while True:
            try:
                params = {
                    "nested": "true",
                    "limit": limit,
                    "offset": offset
                }
                
                # Adicionar filtro de protocolo se fornecido
                if co_protocolo:
                    params["co_protocolo"] = co_protocolo
                    logger.info(f"Fetching participants for protocol {co_protocolo} - Page {page} (offset: {offset}, limit: {limit})")
                else:
                    logger.info(f"Fetching all participants - Page {page} (offset: {offset}, limit: {limit})")
                
                response = self._requests(
                    method="GET",
                    path="/participantes",
                    params=params
                )
                
                if response.status_code == 200:
                    try:
                        data = response.json()
                        
                        if not data or (isinstance(data, list) and len(data) == 0):
                            logger.info(f"No more participant data to fetch. Total records: {len(all_data)}")
                            break
                        
                        batch = data if isinstance(data, list) else [data]
                        all_data.extend(batch)
                        
                        logger.info(f"Fetched {len(batch)} records. Total so far: {len(all_data)}")
                        
                        if len(batch) < limit:
                            logger.info(f"Last batch received. Total records: {len(all_data)}")
                            break
                        
                        offset += limit
                        page += 1
                        
                    except ValueError as json_err:
                        logger.error(f"Invalid JSON in participant response. Response text: '{response.text[:200]}'")
                        break
                else:
                    logger.warning(f"Failed to fetch participant data. Status code: {response.status_code}, Response: {response.text}")
                    break
                    
            except Exception as e:
                logger.error(f"Error fetching participant data on page {page}: {e}")
                break
        
        return all_data    
        
    def _fetch_paginated(self, path: str, params: Optional[Dict[str, Any]] = None, limit: int = 500) -> list[Dict[str, Any]]:
        """Generic GET with limit/offset pagination.

        Args:
            path (str): API endpoint path.
            params (Optional[Dict[str, Any]], optional): Extra query parameters (filters). Defaults to None.
            limit (int, optional): Number of records per request. Defaults to 500.

        Returns:
            list[Dict[str, Any]]: All records returned by the endpoint.
        """
        all_data: list[Dict[str, Any]] = []
        offset = 0
        page = 1

        while True:
            try:
                query = {"nested": "true", "limit": limit, "offset": offset, **(params or {})}
                logger.info(f"GET {path} {params or ''} - Page {page} (offset: {offset}, limit: {limit})")
                response = self._requests(method="GET", path=path, params=query)

                if response.status_code != 200:
                    logger.warning(f"Failed to fetch {path}. Status code: {response.status_code}, Response: {response.text}")
                    break

                try:
                    data = response.json()
                except ValueError:
                    logger.error(f"Invalid JSON from {path}. Response text: '{response.text[:200]}'")
                    break

                if not data:
                    break

                batch = data if isinstance(data, list) else [data]
                all_data.extend(batch)

                if len(batch) < limit:
                    break

                offset += limit
                page += 1

            except Exception as e:
                logger.error(f"Error fetching {path} on page {page}: {e}")
                break

        return all_data

    def _fetch_by_parent_ids(self, path: str, filter_name: str, parent_ids: Optional[list[Any]], limit: int = 500) -> list[Dict[str, Any]]:
        """Fetches a child endpoint once per parent id (or everything when parent_ids is None)."""
        if not parent_ids:
            return self._fetch_paginated(path, limit=limit)

        all_data: list[Dict[str, Any]] = []
        total = len(parent_ids)
        for idx, parent_id in enumerate(parent_ids, 1):
            logger.info(f"{path}: processing {filter_name}={parent_id} ({idx}/{total})")
            all_data.extend(self._fetch_paginated(path, params={filter_name: parent_id}, limit=limit))
        return all_data

    def get_participante_visita(self, co_participantes: Optional[list[Any]] = None, limit: int = 500) -> list[Dict[str, Any]]:
        """Fetches /participante_visita (child of /participantes via co_participante = participantes.id).

        Args:
            co_participantes (Optional[list[Any]], optional): Participant ids to filter. If None, fetches all.
            limit (int, optional): Number of records per request. Defaults to 500.
        """
        return self._fetch_by_parent_ids("/participante_visita", "co_participante", co_participantes, limit)

    def get_participante_visita_procedimento(self, co_protocolo_procedimento: Optional[list[Any]] = None, limit: int = 500) -> list[Dict[str, Any]]:
        """Fetches /participante_visita_procedimento (co_participante_visita = participante_visita.id).

        Args:
            co_protocolo_procedimento (Optional[list[Any]], optional): Visit ids to filter. If None, fetches all.
            limit (int, optional): Number of records per request. Defaults to 500.
        """
        return self._fetch_by_parent_ids("/participante_visita_procedimento", "co_protocolo_procedimento", co_protocolo_procedimento, limit)

    def get_participante_visita_procedimento_executor(self, co_participante_visita_procedimentos: Optional[list[Any]] = None, limit: int = 500) -> list[Dict[str, Any]]:
        """Fetches /participante_visita_procedimento_executor
        (co_participante_visita_procedimento = participante_visita_procedimento.id).

        Args:
            co_participante_visita_procedimentos (Optional[list[Any]], optional): Procedure ids to filter. If None, fetches all.
            limit (int, optional): Number of records per request. Defaults to 500.
        """
        return self._fetch_by_parent_ids(
            "/participante_visita_procedimento_executor",
            "co_participante_visita_procedimento",
            co_participante_visita_procedimentos,
            limit,
        )

    @staticmethod
    def _normalizar_texto(texto: Any) -> str:
        """Lowercases, strips accents and collapses whitespace (e.g. 'CONSULTA  MÉDICA' -> 'consulta medica')."""
        sem_acento = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
        return " ".join(sem_acento.lower().split())

    def get_protocolo_procedimento(self, nome_procedimento_estudo: str = "Consulta Médica", limit: int = 500) -> list[Dict[str, Any]]:
        """Fetches /protocolo_procedimento filtered by nome_procedimento_estudo, tolerant to case/accent variations.

        The API is queried with several spellings of the name (the server filter may be case/accent sensitive),
        results are de-duplicated by 'id' and then kept only when the normalized
        nome_procedimento_estudo matches the normalized name (case, accents and extra spaces ignored).

        Args:
            nome_procedimento_estudo (str, optional): Procedure name. Defaults to "Consulta Médica".
            limit (int, optional): Number of records per request. Defaults to 500.

        Returns:
            list[Dict[str, Any]]: Matching protocolo_procedimento records.
        """
        alvo = self._normalizar_texto(nome_procedimento_estudo)
        sem_acento = unicodedata.normalize("NFKD", nome_procedimento_estudo).encode("ascii", "ignore").decode("ascii")
        variacoes = {
            nome_procedimento_estudo, sem_acento,
            nome_procedimento_estudo.lower(), sem_acento.lower(),
            nome_procedimento_estudo.upper(), sem_acento.upper(),
            nome_procedimento_estudo.capitalize(), sem_acento.capitalize(),
            nome_procedimento_estudo.title(), sem_acento.title(),
        }

        resultados: Dict[Any, Dict[str, Any]] = {}
        for variacao in sorted(variacoes):
            registros = self._fetch_paginated(
                "/protocolo_procedimento", params={"nome_procedimento_estudo": variacao}, limit=limit
            )
            for registro in registros:
                nome = registro.get("nome_procedimento_estudo") if isinstance(registro, dict) else None
                if nome is not None and self._normalizar_texto(nome) != alvo:
                    continue
                chave = registro.get("id", id(registro)) if isinstance(registro, dict) else id(registro)
                resultados[chave] = registro

        logger.info(f"protocolo_procedimento '{nome_procedimento_estudo}': {len(resultados)} registros")
        return list(resultados.values())

#--------------------------------------------------------------------------------------------------------
#TESTING
#--------------------------------------------------------------------------------------------------------
# if __name__ == "__main__":
#     import json
#     logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
#     from dotenv import load_dotenv
#     load_dotenv(override=True)
#     BASE_URL = os.getenv("POLOTRIAL_API_URL")
#     USERNAME = os.getenv("POLOTRIAL_API_USERNAME")
#     PASSWORD = os.getenv("POLOTRIAL_API_PASSWORD")
    
#     print("---Iniciando Teste do Client---")
    
#     try:
#         client = PoloTrialClient(
#             base_url=BASE_URL,
#             username=USERNAME,
#             password=PASSWORD
#         )
        
    #     # Testar get_protocolos
    #     print("\n--- Testando get_protocolos ---")
    #     protocolos = client.get_protocolos()
        
    #     print(f"\nTotal de protocolos obtidos: {len(protocolos)}")
        
    #     # Opção 1: Salvar em arquivo JSON
    #     with open("protocolos_output.json", "w", encoding="utf-8") as f:
    #         json.dump(protocolos, f, indent=2, ensure_ascii=False)
    #     print("✓ Dados salvos em 'protocolos_output.json'")
        
    #     # Opção 2: Imprimir resumo no console
    #     print("\nResumo dos protocolos:")
    #     for protocolo in protocolos:
    #         print(f"- Protocolo ID: {protocolo.get('co_protocolo', 'N/A')}")
    #         print(f"  Nome: {protocolo.get('no_protocolo', 'N/A')}")
    #         print(f"  Status: {protocolo.get('no_status', 'N/A')}")
    #         print()
        
    #     # Opção 3: Imprimir JSON completo (cuidado com tamanho)
    #     # print("\nJSON completo:")
    #     # print(json.dumps(protocolos, indent=2, ensure_ascii=False))
        
    # except Exception as e:
    #     logger.error("Erro ao testar o PoloTrialClient: %s", e)


    # Testar get_participantes