# -*- coding: utf-8 -*-
"""
metais_preparacao_app.py

Dashboard Metais – Preparação → Análise
========================================
Fluxo:
  1. Analista preenche planilha_entrada.xlsx com ID Amostra, Matriz, CA e Preparo (A-E).
  2. App consulta a tabela de métodos (Metodos_Metais.xlsx) para saber quais
     métodos devem receber baixa para aquele tipo de Preparo.
     Ex.: Preparo A → dá baixa em Dureza, Metais Totais I, Metais Totais II, etc.
  3. Para cada ID da planilha de entrada, busca no myLIMS via API os métodos
     da lista do Preparo que estejam em Etapa=Preparação e Área=Metais.
  4. Tabela exibe os itens encontrados para revisão do analista.
  5. Analista seleciona e clica em "Realizar selecionados".
  6. App executa a sequência Selenium (filtro → linha → Realizar → Realizar Etapa).
  7. Todos os itens processados são gravados em historico_metais.xlsx.

Dependências:
    python -m pip install PyQt6 selenium webdriver-manager pandas requests openpyxl

Execução:
    python metais_preparacao_app.py
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import time
import unicodedata
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote

from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QAbstractItemView,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# ---------------------------------------------------------------------------
# Imports pesados carregados sob demanda
# ---------------------------------------------------------------------------
pd = requests = webdriver = None
By = Keys = ChromeOptions = EdgeOptions = None
ChromeService = EdgeService = EC = WebDriverWait = None
ChromeDriverManager = EdgeChromiumDriverManager = None
_DEPENDENCIAS_CARREGADAS = False


def carregar_dependencias_runtime() -> None:
    global pd, requests, webdriver, By, Keys, ChromeOptions, EdgeOptions
    global ChromeService, EdgeService, EC, WebDriverWait
    global ChromeDriverManager, EdgeChromiumDriverManager
    global _DEPENDENCIAS_CARREGADAS
    if _DEPENDENCIAS_CARREGADAS:
        return

    import pandas as _pd
    import requests as _requests
    from selenium import webdriver as _webdriver
    from selenium.webdriver.common.by import By as _By
    from selenium.webdriver.common.keys import Keys as _Keys
    from selenium.webdriver.chrome.options import Options as _ChromeOptions
    from selenium.webdriver.edge.options import Options as _EdgeOptions
    from selenium.webdriver.chrome.service import Service as _ChromeService
    from selenium.webdriver.edge.service import Service as _EdgeService
    from selenium.webdriver.support import expected_conditions as _EC
    from selenium.webdriver.support.ui import WebDriverWait as _WebDriverWait

    try:
        from webdriver_manager.chrome import ChromeDriverManager as _CDM
    except Exception:
        _CDM = None
    try:
        from webdriver_manager.microsoft import EdgeChromiumDriverManager as _EDM
    except Exception:
        _EDM = None

    pd, requests, webdriver = _pd, _requests, _webdriver
    By, Keys = _By, _Keys
    ChromeOptions, EdgeOptions = _ChromeOptions, _EdgeOptions
    ChromeService, EdgeService = _ChromeService, _EdgeService
    EC, WebDriverWait = _EC, _WebDriverWait
    ChromeDriverManager = _CDM
    EdgeChromiumDriverManager = _EDM
    _DEPENDENCIAS_CARREGADAS = True


# ---------------------------------------------------------------------------
# Constantes
# ---------------------------------------------------------------------------
BASE_URL = "https://operator.mylimsweb.cloud"
WORKSPACE_URL = f"{BASE_URL}/Main.cshtml#WorkSpace"
GRID_URL = f"{BASE_URL}/Main.cshtml#AnalysesTasks/AfterReceive/List"

PASTA_APP = os.path.dirname(os.path.abspath(__file__))
ARQ_ENTRADA = os.path.join(PASTA_APP, "planilha_entrada.xlsx")
ARQ_HISTORICO = os.path.join(PASTA_APP, "historico_metais.xlsx")
ARQ_METODOS = os.path.join(PASTA_APP, "Metodos_Metais.xlsx")

# Colunas de preparo no Metodos_Metais.xlsx → letra do Preparo
COLUNAS_PREPARO = {
    "PREPARO A": "A",
    "PREEPARO B": "B",   # typo original mantido para compatibilidade
    "PREPARO B": "B",
    "PREPARO C": "C",
    "PREPARO D": "D",
    "PREPARO E": "E",
}

ETAPAS_PREPARACAO = {"PREPARACAO", "PREPARAÇÃO", "PREPARO", "PREPARATION"}
AREAS_METAIS = {"METAIS", "METALS", "METAL"}


# ---------------------------------------------------------------------------
# Tabela de métodos por Preparo
# ---------------------------------------------------------------------------

class TabelaMetodos:
    """
    Carrega Metodos_Metais.xlsx e indexa quais métodos (por nome normalizado
    e por ID numérico) pertencem a cada tipo de Preparo (A-E).
    """

    def __init__(self, caminho: str):
        self.caminho = caminho
        # preparo_letra -> set de nomes normalizados
        self._por_preparo_norm: Dict[str, Set[str]] = {l: set() for l in "ABCDE"}
        # preparo_letra -> set de IDs (int)
        self._por_preparo_id: Dict[str, Set[int]] = {l: set() for l in "ABCDE"}
        # nome_norm -> lista de preparo letras
        self._metodo_preparo: Dict[str, List[str]] = {}
        self._carregar()

    def _carregar(self):
        import openpyxl
        wb = openpyxl.load_workbook(self.caminho, data_only=True)
        ws = wb.active
        cabecalho = [str(c.value or "").strip() for c in ws[1]]

        # Mapeia coluna -> letra do preparo
        col_preparo: Dict[int, str] = {}
        for i, nome_col in enumerate(cabecalho):
            letra = COLUNAS_PREPARO.get(nome_col.upper())
            if letra:
                col_preparo[i] = letra

        col_id = next((i for i, h in enumerate(cabecalho) if h.lower() == "id"), None)
        col_nome = next(
            (i for i, h in enumerate(cabecalho) if "identific" in h.lower()),
            None,
        )

        for row in ws.iter_rows(min_row=2, values_only=True):
            if not any(row):
                continue
            id_val = row[col_id] if col_id is not None else None
            nome_val = row[col_nome] if col_nome is not None else None
            if not nome_val:
                continue
            nome_n = norm(str(nome_val))

            for col_idx, letra in col_preparo.items():
                marcado = str(row[col_idx] or "").strip().upper() in ("X", "S", "SIM", "1")
                if marcado:
                    self._por_preparo_norm[letra].add(nome_n)
                    if id_val and str(id_val).isdigit():
                        self._por_preparo_id[letra].add(int(id_val))
                    self._metodo_preparo.setdefault(nome_n, [])
                    if letra not in self._metodo_preparo[nome_n]:
                        self._metodo_preparo[nome_n].append(letra)

    def metodos_do_preparo(self, letra: str) -> Set[str]:
        """Retorna set de nomes normalizados dos métodos do Preparo X."""
        return self._por_preparo_norm.get(letra.upper(), set())

    def ids_do_preparo(self, letra: str) -> Set[int]:
        """Retorna set de IDs numéricos do Preparo X."""
        return self._por_preparo_id.get(letra.upper(), set())

    def preparo_do_metodo(self, nome: str) -> List[str]:
        return self._metodo_preparo.get(norm(nome), [])

    def metodo_pertence_ao_preparo(self, nome: str, letra: str) -> bool:
        return norm(nome) in self._por_preparo_norm.get(letra.upper(), set())

    def todas_letras(self) -> List[str]:
        return sorted(k for k, v in self._por_preparo_norm.items() if v)

    def resumo(self) -> str:
        linhas = []
        for letra in self.todas_letras():
            nomes = sorted(self._por_preparo_norm[letra])
            linhas.append(f"Preparo {letra} ({len(nomes)} métodos): {', '.join(nomes[:5])}{'…' if len(nomes) > 5 else ''}")
        return "\n".join(linhas)


# ---------------------------------------------------------------------------
# Utilidades gerais
# ---------------------------------------------------------------------------

def norm(txt: Any) -> str:
    s = "" if txt is None else str(txt)
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^A-Za-z0-9]+", " ", s.upper())
    return re.sub(r"\s+", " ", s).strip()


def eh_etapa_preparacao(texto: Any) -> bool:
    n = norm(texto)
    return any(t in n for t in ETAPAS_PREPARACAO)


def eh_area_metais(texto: Any) -> bool:
    n = norm(texto)
    return any(t in n for t in AREAS_METAIS)


def get_nested(obj: Any, path: str, default: Any = None) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            real_key = next((k for k in cur if str(k).lower() == part.lower()), None)
            if real_key is None:
                return default
            cur = cur[real_key]
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if idx < len(cur) else default
        else:
            return default
    return default if cur is None else cur


def first_value(obj: Dict, paths: Iterable[str], default: Any = "") -> Any:
    if not isinstance(obj, dict):
        return default
    for p in paths:
        val = get_nested(obj, p, None)
        if val not in (None, "", [], {}):
            return val
    return default


def first_text(obj: Dict, paths: Iterable[str]) -> str:
    val = first_value(obj, paths, "")
    if isinstance(val, dict):
        for k in ("Identification", "Name", "Description", "DisplayValue", "Value"):
            if val.get(k):
                return str(val[k]).strip()
        return ""
    return str(val).strip() if val not in (None, "") else ""


def extrair_lista(payload: Any) -> List[Dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for k in ("Items", "Result", "result", "value", "Value", "Data", "items", "Results"):
            v = payload.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


def parse_date(value: Any) -> Optional[datetime]:
    if value in (None, "", [], {}):
        return None
    txt = str(value).strip()
    for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(txt, fmt)
        except Exception:
            pass
    try:
        txt2 = txt.replace("Z", "+00:00")
        dt = datetime.fromisoformat(txt2)
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except Exception:
        pass
    return None


def fmt_date(dt: Optional[datetime]) -> str:
    return "" if not dt else dt.strftime("%d/%m/%Y %H:%M")


# ---------------------------------------------------------------------------
# Selenium – navegador
# ---------------------------------------------------------------------------

def achar_chrome() -> str:
    paths = [
        shutil.which("chrome"), shutil.which("google-chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    return next((p for p in paths if p and os.path.exists(p)), "")


def achar_edge() -> str:
    paths = [
        shutil.which("msedge"),
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    return next((p for p in paths if p and os.path.exists(p)), "")


def _iniciar_navegador_impl():
    chrome = achar_chrome()
    if chrome:
        opts = ChromeOptions()
        opts.binary_location = chrome
        opts.add_argument("--start-maximized")
        opts.add_argument("--disable-notifications")
        opts.add_argument("--disable-popup-blocking")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        profile = os.path.join(os.environ.get("LOCALAPPDATA", os.getcwd()), "OperatorLab", "MetaisPrep_Chrome")
        os.makedirs(profile, exist_ok=True)
        opts.add_argument(f"--user-data-dir={profile}")
        if ChromeDriverManager:
            return webdriver.Chrome(service=ChromeService(ChromeDriverManager().install()), options=opts)
        return webdriver.Chrome(options=opts)

    edge = achar_edge()
    if edge:
        opts = EdgeOptions()
        opts.use_chromium = True
        opts.binary_location = edge
        opts.add_argument("--start-maximized")
        opts.add_argument("--disable-notifications")
        opts.add_argument("--disable-popup-blocking")
        opts.add_argument("--disable-blink-features=AutomationControlled")
        profile = os.path.join(os.environ.get("LOCALAPPDATA", os.getcwd()), "OperatorLab", "MetaisPrep_Edge")
        os.makedirs(profile, exist_ok=True)
        opts.add_argument(f"--user-data-dir={profile}")
        if EdgeChromiumDriverManager:
            return webdriver.Edge(service=EdgeService(EdgeChromiumDriverManager().install()), options=opts)
        return webdriver.Edge(options=opts)

    raise RuntimeError("Não encontrei Chrome nem Edge instalado.")


def mensagem_inicio_navegador(erro: Any) -> str:
    texto = str(erro)
    if "DevToolsActivePort" in texto or "Chrome failed to start" in texto:
        return (
            "O perfil do Chrome usado pelo dashboard já está aberto ou ficou preso. "
            "Feche a janela automatizada do myLIMS e tente novamente."
        )
    return texto


def iniciar_navegador():
    carregar_dependencias_runtime()
    try:
        return _iniciar_navegador_impl()
    except Exception as exc:
        raise RuntimeError(mensagem_inicio_navegador(exc)) from exc


def encerrar_driver(driver: Any) -> None:
    if driver is None:
        return
    try:
        driver.quit()
    except Exception:
        pass


def texto_body_driver(driver: Any) -> str:
    try:
        return driver.find_element(By.TAG_NAME, "body").text or ""
    except Exception:
        return ""


def texto_muitos_usuarios(txt: Any) -> bool:
    texto = norm(txt)
    return "MUITOS" in texto and ("USUARIOS" in texto or ("USU" in texto and "RIOS" in texto))


def pagina_muitos_usuarios(driver: Any) -> bool:
    return texto_muitos_usuarios(texto_body_driver(driver))


ABC_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZÁÀÂÃÉÊÍÓÔÕÚÇ"
ABC_LOWER = "abcdefghijklmnopqrstuvwxyzáàâãéêíóôõúç"


def clicar_tentar_novamente_muitos_usuarios(driver: Any) -> bool:
    if not pagina_muitos_usuarios(driver):
        return False
    xpaths = [
        f"//button[contains(translate(normalize-space(.), '{ABC_UPPER}', '{ABC_LOWER}'), 'tentar novamente')]",
        f"//*[self::button or self::a or @role='button'][contains(translate(normalize-space(.), '{ABC_UPPER}', '{ABC_LOWER}'), 'tentar novamente')]",
    ]
    for xp in xpaths:
        for btn in driver.find_elements(By.XPATH, xp):
            try:
                if btn.is_displayed() and btn.is_enabled():
                    driver.execute_script("arguments[0].click();", btn)
                    return True
            except Exception:
                continue
    return False


# ---------------------------------------------------------------------------
# Cliente API myLIMS
# ---------------------------------------------------------------------------

class MyLimsClient:
    def __init__(self, driver, log):
        self.driver = driver
        self.log = log
        self.session = None
        self.update_session()

    def update_session(self):
        self.session = requests.Session()
        try:
            ua = self.driver.execute_script("return navigator.userAgent;")
        except Exception:
            ua = "Mozilla/5.0"
        self.session.headers.update({
            "User-Agent": ua,
            "Accept": "application/json, text/plain, */*",
            "Referer": f"{BASE_URL}/Main.cshtml",
            "Origin": BASE_URL,
            "X-Requested-With": "XMLHttpRequest",
        })
        for c in self.driver.get_cookies():
            try:
                self.session.cookies.set(c["name"], c["value"], domain=c.get("domain"), path=c.get("path", "/"))
            except Exception:
                self.session.cookies.set(c["name"], c["value"])

    def get_json(self, url: str, timeout: int = 60) -> Optional[Any]:
        try:
            resp = self.session.get(url, timeout=timeout)
            if not resp.ok:
                self.log(f"HTTP {resp.status_code}: {url}")
                return None
            text = resp.text or ""
            if not text.lstrip().startswith(("{", "[")):
                return None
            return resp.json()
        except Exception as e:
            self.log(f"Falha GET {url}: {e}")
            return None

    def validar_sessao(self) -> bool:
        url = f"{BASE_URL}/api/SampleMethodApi/GetTaskList?beforeReceive=false&%24top=1"
        return self.get_json(url, timeout=20) is not None

    def buscar_tarefas_por_sample_id(self, sample_id: str) -> List[Dict]:
        """Retorna todas as tarefas em Preparação/Metais para o ID informado."""
        filtro = f"(Sample/Id eq {sample_id} and InExecution eq false)"
        url = (
            f"{BASE_URL}/api/SampleMethodApi/GetTaskList"
            f"?beforeReceive=false"
            f"&%24filter={quote(filtro, safe='()/ $=')}"
            f"&%24top=100"
        )
        items = extrair_lista(self.get_json(url, timeout=60))
        resultado = []
        for item in items:
            etapa = _extrair_etapa(item)
            area = first_text(first_value(item, ["ServiceArea"], {}), ["Identification"])
            if eh_etapa_preparacao(etapa) and eh_area_metais(area):
                resultado.append(item)
        return resultado


def _extrair_etapa(item: Dict) -> str:
    """Extrai o nome da etapa atual do item da API."""
    # Tenta diferentes caminhos que o myLIMS pode usar
    etapa = first_text(
        first_value(item, ["CurrentStatus"], {}) or {},
        ["MethodStatus.Identification", "MethodStatus"],
    )
    if not etapa:
        status_obj = item.get("CurrentStatus") or {}
        if isinstance(status_obj, dict):
            ms = status_obj.get("MethodStatus") or {}
            etapa = ms.get("Identification", "") if isinstance(ms, dict) else str(ms)
    if not etapa:
        etapa = first_value(item, ["CurrentStatus.MethodStatus.Identification"], "")
    return str(etapa).strip()


# ---------------------------------------------------------------------------
# Leitura de planilhas
# ---------------------------------------------------------------------------

def ler_planilha_entrada(caminho: str) -> List[Dict]:
    """
    Lê planilha_entrada.xlsx.
    Colunas esperadas: ID Amostra, Matriz, CA, Preparo
    """
    import openpyxl
    wb = openpyxl.load_workbook(caminho, data_only=True)
    ws = wb.active
    cab = [str(c.value or "").strip() for c in ws[1]]
    linhas = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not any(cell is not None and str(cell).strip() for cell in row):
            continue
        data = {cab[i]: (str(row[i]).strip() if row[i] is not None else "") for i in range(len(cab))}
        entrada = {
            "ID Amostra": (data.get("ID Amostra") or data.get("ID") or "").strip(),
            "Matriz": (data.get("Matriz") or data.get("MATRIZ") or "").strip(),
            "CA": (data.get("CA") or "").strip(),
            "Preparo": (data.get("Preparo") or data.get("PREPARO") or "").strip().upper(),
        }
        if entrada["ID Amostra"]:
            linhas.append(entrada)
    return linhas


# ---------------------------------------------------------------------------
# Gravação do histórico
# ---------------------------------------------------------------------------

def gravar_historico(registros: List[Dict]):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    cab = ["Data Processamento", "ID Amostra", "Matriz", "CA", "Preparo", "Método", "Status", "Observação"]

    def borda():
        lado = Side(style="thin")
        return Border(left=lado, right=lado, top=lado, bottom=lado)

    if os.path.exists(ARQ_HISTORICO):
        wb = openpyxl.load_workbook(ARQ_HISTORICO)
        ws = wb["Histórico"] if "Histórico" in wb.sheetnames else wb.active
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Histórico"
        fill_h = PatternFill("solid", fgColor="375623")
        font_h = Font(bold=True, color="FFFFFF", size=11)
        for col, txt in enumerate(cab, 1):
            cell = ws.cell(row=1, column=col, value=txt)
            cell.fill = fill_h
            cell.font = font_h
            cell.alignment = Alignment(horizontal="center")
            cell.border = borda()
        larguras = [22, 14, 14, 18, 10, 42, 14, 40]
        for col, larg in enumerate(larguras, 1):
            ws.column_dimensions[get_column_letter(col)].width = larg

    for reg in registros:
        ws.append([
            reg.get("Data Processamento", ""),
            reg.get("ID Amostra", ""),
            reg.get("Matriz", ""),
            reg.get("CA", ""),
            reg.get("Preparo", ""),
            reg.get("Método", ""),
            reg.get("Status", ""),
            reg.get("Observação", ""),
        ])

    wb.save(ARQ_HISTORICO)


# ---------------------------------------------------------------------------
# Worker de coleta
# ---------------------------------------------------------------------------

class ColetaWorker(QThread):
    log_msg = pyqtSignal(str)
    progress = pyqtSignal(int)
    done = pyqtSignal(object)   # list[dict]
    error = pyqtSignal(str)

    def __init__(self, login: str, senha: str, entradas: List[Dict], tabela_metodos: TabelaMetodos):
        super().__init__()
        self.login = login
        self.senha = senha
        self.entradas = entradas
        self.tabela_metodos = tabela_metodos
        self.driver = None

    def log(self, msg: str):
        self.log_msg.emit(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

    def run(self):
        try:
            self.log("Carregando componentes...")
            carregar_dependencias_runtime()
            self.log("Abrindo navegador para login no myLIMS...")
            self.driver = iniciar_navegador()
            self.driver.get(WORKSPACE_URL)
            time.sleep(3)

            url_atual = self.driver.current_url.lower()
            if "identitycenter" in url_atual or "account/login" in url_atual:
                self.log("Preenchendo login e senha...")
                wait = WebDriverWait(self.driver, 90)

                def find_first(sels):
                    last = None
                    for by, sel in sels:
                        try:
                            return wait.until(EC.element_to_be_clickable((by, sel)))
                        except Exception as e:
                            last = e
                    raise last

                u = find_first([
                    (By.ID, "Username"), (By.NAME, "Username"), (By.NAME, "username"),
                    (By.CSS_SELECTOR, "input[type='email']"), (By.CSS_SELECTOR, "input[type='text']"),
                ])
                p = find_first([
                    (By.ID, "Password"), (By.NAME, "Password"), (By.NAME, "password"),
                    (By.CSS_SELECTOR, "input[type='password']"),
                ])

                u.click(); u.send_keys(Keys.CONTROL, "a"); u.send_keys(Keys.BACKSPACE); u.send_keys(self.login)
                p.click(); p.send_keys(Keys.CONTROL, "a"); p.send_keys(Keys.BACKSPACE); p.send_keys(self.senha)

                clicou = False
                for xp in [
                    "//button[contains(.,'Fazer login')]", "//input[@type='submit']",
                    "//button[contains(.,'Entrar')]", "//button[contains(.,'Login')]",
                ]:
                    try:
                        btn = self.driver.find_element(By.XPATH, xp)
                        self.driver.execute_script("arguments[0].click();", btn)
                        clicou = True
                        break
                    except Exception:
                        pass
                if not clicou:
                    p.send_keys(Keys.ENTER)

            self.log("Validando sessão via API...")
            client = MyLimsClient(self.driver, self.log)
            deadline = time.time() + 600
            ultimo_retry_muitos_usuarios = 0.0
            while time.time() < deadline:
                if pagina_muitos_usuarios(self.driver):
                    if time.time() - ultimo_retry_muitos_usuarios >= 15:
                        self.log("myLIMS informou 'Muitos usuarios'. Tentando novamente...")
                        if clicar_tentar_novamente_muitos_usuarios(self.driver):
                            ultimo_retry_muitos_usuarios = time.time()
                            time.sleep(5)
                            continue
                    time.sleep(3)
                    continue
                client.update_session()
                if client.validar_sessao():
                    break
                time.sleep(3)
            else:
                raise RuntimeError("Sessão não validou. Verifique login/senha ou MFA pendente.")

            self.progress.emit(15)
            linhas: List[Dict] = []
            total = len(self.entradas)

            for i, entrada in enumerate(self.entradas, 1):
                sid = entrada["ID Amostra"]
                preparo = entrada.get("Preparo", "")
                self.log(f"Buscando ID {sid} | Preparo {preparo} ({i}/{total})...")

                # Métodos esperados para este Preparo
                metodos_esperados = self.tabela_metodos.metodos_do_preparo(preparo) if preparo else set()
                if preparo and not metodos_esperados:
                    self.log(f"  ⚠ Preparo '{preparo}' não encontrado na tabela de métodos.")

                # Busca tarefas no myLIMS para este ID
                tarefas = client.buscar_tarefas_por_sample_id(sid)

                if not tarefas:
                    self.log(f"  ⚠ ID {sid}: sem tarefas em Preparação/Metais no myLIMS.")
                    linhas.append(_linha_nao_encontrada(sid, entrada, "sem tarefas em Preparação/Metais"))
                    self.progress.emit(15 + int(i / total * 80))
                    continue

                # Filtra apenas os métodos que pertencem ao Preparo informado
                encontrados_no_preparo = []
                fora_do_preparo = []
                for t in tarefas:
                    nome_metodo = first_text(first_value(t, ["Method"], {}), ["Identification"])
                    if not preparo or self.tabela_metodos.metodo_pertence_ao_preparo(nome_metodo, preparo):
                        encontrados_no_preparo.append(t)
                    else:
                        fora_do_preparo.append(nome_metodo)

                if fora_do_preparo:
                    self.log(f"  ℹ ID {sid}: {len(fora_do_preparo)} método(s) em outros Preparos ignorados: {fora_do_preparo[:3]}")

                if not encontrados_no_preparo:
                    self.log(f"  ⚠ ID {sid}: nenhum método do Preparo {preparo} encontrado no myLIMS.")
                    linhas.append(_linha_nao_encontrada(sid, entrada, f"nenhum método do Preparo {preparo} encontrado"))
                    self.progress.emit(15 + int(i / total * 80))
                    continue

                for t in encontrados_no_preparo:
                    linhas.append(_tarefa_para_linha(t, entrada))

                self.log(f"  ✓ ID {sid}: {len(encontrados_no_preparo)} método(s) do Preparo {preparo} encontrados.")
                self.progress.emit(15 + int(i / total * 80))

            self.progress.emit(100)
            self.done.emit(linhas)

        except Exception as e:
            encerrar_driver(self.driver)
            self.driver = None
            self.error.emit(str(e))


def _tarefa_para_linha(item: Dict, entrada: Dict) -> Dict[str, Any]:
    sample = first_value(item, ["Sample"], {}) or {}
    method = first_value(item, ["Method"], {}) or {}
    service = first_value(item, ["ServiceArea"], {}) or {}
    etapa = _extrair_etapa(item)

    sample_id = first_value(sample, ["Id"], first_value(item, ["SampleId"], ""))
    metodo = first_text(method, ["Identification"])
    coleta = parse_date(first_value(sample, ["TakenDateTime"], None))
    recebido = parse_date(first_value(sample, ["ReceivedTime"], None))
    prazo = parse_date(first_value(item, ["AnalysisDeadline"], None))

    return {
        "__ID_AMOSTRA__": str(sample_id),
        "__METODO__": metodo,
        "__SAMPLE_METHOD_ID__": first_value(item, ["SampleMethodId", "Id"], ""),
        "_NAO_ENCONTRADO": False,
        "ID Amostra": str(sample_id),
        "Nº Amostra": first_text(sample, ["ControlNumber"]),
        "Identificação": first_text(sample, ["Identification"]),
        "Matriz": entrada.get("Matriz", ""),
        "CA": entrada.get("CA", ""),
        "Preparo": entrada.get("Preparo", ""),
        "Método": metodo,
        "Etapa": etapa or "Preparação",
        "Área Serviço": first_text(service, ["Identification"]),
        "Data Coleta": fmt_date(coleta),
        "Data Recebimento": fmt_date(recebido),
        "Prazo Análise": fmt_date(prazo),
    }


def _linha_nao_encontrada(sid: str, entrada: Dict, motivo: str) -> Dict[str, Any]:
    return {
        "__ID_AMOSTRA__": sid,
        "__METODO__": "",
        "__SAMPLE_METHOD_ID__": "",
        "_NAO_ENCONTRADO": True,
        "ID Amostra": sid,
        "Nº Amostra": "",
        "Identificação": "",
        "Matriz": entrada.get("Matriz", ""),
        "CA": entrada.get("CA", ""),
        "Preparo": entrada.get("Preparo", ""),
        "Método": f"⚠ {motivo}",
        "Etapa": "",
        "Área Serviço": "",
        "Data Coleta": "",
        "Data Recebimento": "",
        "Prazo Análise": "",
    }


# ---------------------------------------------------------------------------
# Helpers Selenium
# ---------------------------------------------------------------------------

ABC_UP = ABC_UPPER
ABC_LO = ABC_LOWER


def _xpaths_botao(texto: str) -> List[str]:
    alvo = texto.strip().lower()
    cond = (
        f"translate(normalize-space(string(.)),'{ABC_UP}','{ABC_LO}')='{alvo}' "
        f"or translate(normalize-space(@value),'{ABC_UP}','{ABC_LO}')='{alvo}'"
    )
    return [f"//*[self::button or self::a or self::input or @role='button'][{cond}]"]


def _btn_visivel(driver, textos: List[str]):
    for texto in textos:
        for xp in _xpaths_botao(texto):
            for btn in driver.find_elements(By.XPATH, xp):
                try:
                    valor = btn.get_attribute("value") or ""
                    txt_btn = btn.text or ""
                    alvo = norm(texto)
                    if btn.is_displayed() and btn.is_enabled() and (norm(txt_btn) == alvo or norm(valor) == alvo):
                        return btn
                except Exception:
                    continue
    return None


def _clicar_btn(driver, textos: List[str], timeout: int = 30):
    deadline = time.monotonic() + timeout
    while time.monotonic() <= deadline:
        btn = _btn_visivel(driver, textos)
        if btn:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
            time.sleep(0.15)
            driver.execute_script("arguments[0].click();", btn)
            return
        time.sleep(0.3)
    raise RuntimeError(f"Botão não encontrado: {textos}")


def _texto_modal_sucesso(txt: Any) -> bool:
    n = norm(txt)
    return "SUCESSO" in n and ("REALIZAD" in n or "ETAPA" in n)


def _confirmar_modal(driver) -> Optional[str]:
    try:
        alert = driver.switch_to.alert
        _ = alert.text
        alert.accept()
        return "alerta"
    except Exception:
        pass

    try:
        body_txt = driver.find_element(By.TAG_NAME, "body").text or ""
    except Exception:
        body_txt = ""

    sucesso = _texto_modal_sucesso(body_txt)
    dialogos = []
    try:
        dialogos = [
            d for d in driver.find_elements(
                By.XPATH,
                "//*[@role='dialog' or contains(@class,'k-window') or contains(@class,'modal') or contains(@class,'ui-dialog')]",
            )
            if d.is_displayed()
        ]
    except Exception:
        pass

    if not dialogos and not sucesso:
        return None

    textos = ["OK", "Ok"] if sucesso else ["Confirmar", "Sim", "OK", "Ok"]
    try:
        _clicar_btn(driver, textos, timeout=3)
        return "sucesso" if sucesso else "confirmacao"
    except RuntimeError:
        return None


def _aguardar_e_confirmar(driver, timeout: int = 8) -> Optional[str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() <= deadline:
        tipo = _confirmar_modal(driver)
        if tipo:
            return tipo
        time.sleep(0.2)
    return None


def _clicar_com_confirmacoes(driver, textos: List[str], timeout: int = 75) -> Optional[str]:
    deadline = time.monotonic() + timeout
    ultimo_modal = None
    while time.monotonic() <= deadline:
        tipo = _confirmar_modal(driver)
        if tipo:
            ultimo_modal = tipo
            time.sleep(0.6)
            continue
        btn = _btn_visivel(driver, textos)
        if btn:
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", btn)
            time.sleep(0.15)
            driver.execute_script("arguments[0].click();", btn)
            return ultimo_modal
        time.sleep(0.3)
    raise RuntimeError(f"Botão '{textos}' não encontrado em {timeout}s")


def _id_pattern(sample_id: str):
    return re.compile(rf"(?<!\d){re.escape(str(sample_id).strip())}(?!\d)")


def _escolher_linha(textos: List[str], sample_id: str, metodo: str) -> int:
    pat = _id_pattern(sample_id)
    metodo_n = norm(metodo)
    candidatos = [i for i, t in enumerate(textos) if pat.search(t or "")]
    exatos = [i for i in candidatos if not metodo_n or metodo_n in norm(textos[i])]
    if not exatos:
        raise RuntimeError(f"Linha não encontrada: ID {sample_id}, método {metodo}.")
    if len(exatos) > 1:
        raise RuntimeError(f"Seleção ambígua: {len(exatos)} linhas para ID {sample_id}, método {metodo}.")
    return exatos[0]


def _linha_presente(textos: List[str], sample_id: str, metodo: str) -> bool:
    try:
        _escolher_linha(textos, sample_id, metodo)
        return True
    except RuntimeError:
        return False


# ---------------------------------------------------------------------------
# Interface principal
# ---------------------------------------------------------------------------

COLS_VISIVEIS = [
    "ID Amostra", "Nº Amostra", "Identificação",
    "Matriz", "CA", "Preparo", "Método", "Etapa", "Área Serviço",
    "Data Coleta", "Data Recebimento", "Prazo Análise",
]
COLS_INTERNAS = ["__ID_AMOSTRA__", "__METODO__", "__SAMPLE_METHOD_ID__", "_NAO_ENCONTRADO"]
TODAS_COLS = COLS_VISIVEIS + COLS_INTERNAS


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Metais – Preparação → Análise")
        self.resize(1450, 830)

        self.driver = None
        self.worker: Optional[ColetaWorker] = None
        self.tabela_metodos: Optional[TabelaMetodos] = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # --- Controles ---
        box = QGroupBox("Configuração")
        grid = QGridLayout(box)

        self.login_input = QLineEdit()
        self.login_input.setPlaceholderText("login@operatorlab.com.br")
        self.senha_input = QLineEdit()
        self.senha_input.setPlaceholderText("senha")
        self.senha_input.setEchoMode(QLineEdit.EchoMode.Password)

        self.entrada_path = QLineEdit(ARQ_ENTRADA)
        self.entrada_path.setPlaceholderText("planilha_entrada.xlsx")
        self.btn_browse = QPushButton("...")
        self.btn_browse.setMaximumWidth(36)
        self.btn_browse.clicked.connect(self.browse_entrada)

        self.metodos_path = QLineEdit(ARQ_METODOS)
        self.metodos_path.setPlaceholderText("Metodos_Metais.xlsx")
        self.btn_browse_met = QPushButton("...")
        self.btn_browse_met.setMaximumWidth(36)
        self.btn_browse_met.clicked.connect(self.browse_metodos)

        self.btn_run = QPushButton("Carregar do myLIMS")
        self.btn_run.clicked.connect(self.run)

        self.btn_realizar = QPushButton("Realizar selecionados")
        self.btn_realizar.setEnabled(False)
        self.btn_realizar.clicked.connect(self.realizar_selecionados)

        self.btn_hist = QPushButton("Abrir histórico")
        self.btn_hist.clicked.connect(self.abrir_historico)

        self.btn_criar = QPushButton("Criar planilhas modelo")
        self.btn_criar.clicked.connect(self.criar_planilhas)

        self.btn_ver_metodos = QPushButton("Ver tabela de métodos")
        self.btn_ver_metodos.clicked.connect(self.ver_tabela_metodos)

        grid.addWidget(QLabel("Login:"), 0, 0)
        grid.addWidget(self.login_input, 0, 1)
        grid.addWidget(QLabel("Senha:"), 0, 2)
        grid.addWidget(self.senha_input, 0, 3)
        grid.addWidget(self.btn_run, 0, 4)
        grid.addWidget(self.btn_realizar, 0, 5)
        grid.addWidget(self.btn_hist, 0, 6)
        grid.addWidget(self.btn_criar, 0, 7)
        grid.addWidget(self.btn_ver_metodos, 0, 8)

        grid.addWidget(QLabel("Planilha entrada:"), 1, 0)
        grid.addWidget(self.entrada_path, 1, 1, 1, 2)
        grid.addWidget(self.btn_browse, 1, 3)
        grid.addWidget(QLabel("Tabela métodos:"), 1, 4)
        grid.addWidget(self.metodos_path, 1, 5, 1, 2)
        grid.addWidget(self.btn_browse_met, 1, 7)

        layout.addWidget(box)

        self.progress = QProgressBar()
        layout.addWidget(self.progress)

        self.tabs = QTabWidget()
        self.tbl = QTableWidget()
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.tabs.addTab(self.tbl, "Itens – Preparação/Metais")
        self.tabs.addTab(self.log_text, "Log")
        layout.addWidget(self.tabs, 1)

        self._info = QLabel(
            "Preencha planilha_entrada.xlsx (ID Amostra, Matriz, CA, Preparo) "
            "e clique em 'Carregar do myLIMS'."
        )
        layout.addWidget(self._info)

    # ------------------------------------------------------------------
    def log(self, msg: str):
        self.log_text.append(msg)

    def browse_entrada(self):
        path, _ = QFileDialog.getOpenFileName(self, "Planilha de entrada", PASTA_APP, "Excel (*.xlsx)")
        if path:
            self.entrada_path.setText(path)

    def browse_metodos(self):
        path, _ = QFileDialog.getOpenFileName(self, "Tabela de métodos", PASTA_APP, "Excel (*.xlsx)")
        if path:
            self.metodos_path.setText(path)

    def criar_planilhas(self):
        try:
            _criar_planilha_entrada()
            _criar_historico_vazio()
            QMessageBox.information(self, "Planilhas criadas",
                f"planilha_entrada.xlsx e historico_metais.xlsx criados em:\n{PASTA_APP}")
        except Exception as e:
            QMessageBox.critical(self, "Erro", str(e))

    def ver_tabela_metodos(self):
        cam = self.metodos_path.text().strip()
        if not os.path.exists(cam):
            QMessageBox.warning(self, "Arquivo não encontrado", cam)
            return
        try:
            tm = TabelaMetodos(cam)
            resumo = tm.resumo()
            QMessageBox.information(self, "Tabela de métodos por Preparo", resumo or "(vazia)")
        except Exception as e:
            QMessageBox.critical(self, "Erro ao ler tabela", str(e))

    def abrir_historico(self):
        if not os.path.exists(ARQ_HISTORICO):
            QMessageBox.warning(self, "Histórico", "Nenhum histórico encontrado ainda.")
            return
        try:
            os.startfile(ARQ_HISTORICO)
        except Exception:
            try:
                import subprocess
                subprocess.Popen(["xdg-open", ARQ_HISTORICO])
            except Exception as e:
                QMessageBox.information(self, "Histórico", f"Arquivo: {ARQ_HISTORICO}\n{e}")

    # ------------------------------------------------------------------
    def run(self):
        caminho_entrada = self.entrada_path.text().strip()
        caminho_metodos = self.metodos_path.text().strip()

        if not os.path.exists(caminho_entrada):
            QMessageBox.warning(self, "Arquivo não encontrado",
                f"Planilha de entrada não encontrada:\n{caminho_entrada}\n\n"
                "Clique em 'Criar planilhas modelo' para gerar o template.")
            return
        if not os.path.exists(caminho_metodos):
            QMessageBox.warning(self, "Arquivo não encontrado",
                f"Tabela de métodos não encontrada:\n{caminho_metodos}")
            return

        login = self.login_input.text().strip()
        senha = self.senha_input.text()
        if not login or not senha:
            QMessageBox.warning(self, "Atenção", "Preencha login e senha.")
            return

        try:
            entradas = ler_planilha_entrada(caminho_entrada)
        except Exception as e:
            QMessageBox.critical(self, "Erro ao ler planilha", str(e))
            return

        if not entradas:
            QMessageBox.warning(self, "Planilha vazia", "Nenhum ID Amostra encontrado.")
            return

        # Valida que todos têm Preparo
        sem_preparo = [e["ID Amostra"] for e in entradas if not e.get("Preparo")]
        if sem_preparo:
            resp = QMessageBox.question(
                self, "Preparo não informado",
                f"Os IDs a seguir não têm Preparo preenchido:\n{', '.join(sem_preparo)}\n\n"
                "Sem o Preparo o app não sabe quais métodos realizar. Continuar mesmo assim?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if resp != QMessageBox.StandardButton.Yes:
                return

        try:
            self.tabela_metodos = TabelaMetodos(caminho_metodos)
            self.log(f"Tabela de métodos carregada: {caminho_metodos}")
            self.log(self.tabela_metodos.resumo())
        except Exception as e:
            QMessageBox.critical(self, "Erro ao ler tabela de métodos", str(e))
            return

        self.log(f"IDs na entrada: {[e['ID Amostra'] for e in entradas]}")

        encerrar_driver(self.driver)
        if self.worker and self.worker.driver is self.driver:
            self.worker.driver = None
        self.driver = None

        self.btn_run.setEnabled(False)
        self.btn_realizar.setEnabled(False)
        self.progress.setValue(0)
        self.log_text.clear()

        self.worker = ColetaWorker(login, senha, entradas, self.tabela_metodos)
        self.worker.log_msg.connect(self.log)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.done.connect(self.on_done)
        self.worker.error.connect(self.on_error)
        self.worker.finished.connect(lambda: self.btn_run.setEnabled(True))
        self.worker.start()

    def on_done(self, linhas: List[Dict]):
        self.driver = self.worker.driver if self.worker else None
        self._popular_tabela(linhas)
        validos = sum(1 for l in linhas if not l.get("_NAO_ENCONTRADO"))
        self.btn_realizar.setEnabled(validos > 0 and self.driver is not None)
        self._info.setText(
            f"{validos} método(s) encontrados em Preparação/Metais. "
            "Selecione e clique em 'Realizar selecionados'."
        )
        self.tabs.setCurrentWidget(self.tbl)
        self.log(f"Concluído. {validos} método(s) prontos para realizar.")

    def on_error(self, msg: str):
        encerrar_driver(self.driver)
        self.driver = None
        if self.worker:
            encerrar_driver(self.worker.driver)
            self.worker.driver = None
        self.log(f"ERRO: {msg}")
        QMessageBox.critical(self, "Erro", msg)

    # ------------------------------------------------------------------
    def _popular_tabela(self, linhas: List[Dict]):
        tbl = self.tbl
        tbl.clear()
        tbl.setSortingEnabled(False)

        if not linhas:
            tbl.setRowCount(0)
            tbl.setColumnCount(0)
            return

        tbl.setColumnCount(len(TODAS_COLS))
        tbl.setRowCount(len(linhas))
        tbl.setHorizontalHeaderLabels(TODAS_COLS)

        for idx in range(len(COLS_VISIVEIS), len(TODAS_COLS)):
            tbl.setColumnHidden(idx, True)

        for r, linha in enumerate(linhas):
            nao_enc = bool(linha.get("_NAO_ENCONTRADO"))
            for c, col in enumerate(TODAS_COLS):
                val = linha.get(col, "")
                item = QTableWidgetItem(str(val) if val is not None else "")
                if nao_enc:
                    item.setBackground(Qt.GlobalColor.yellow)
                tbl.setItem(r, c, item)

        tbl.setSortingEnabled(True)
        tbl.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tbl.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        tbl.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        tbl.horizontalHeader().setStretchLastSection(False)
        tbl.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        tbl.setWordWrap(False)
        tbl.resizeColumnsToContents()

    def _linhas_selecionadas(self) -> List[Dict]:
        selected = self.tbl.selectionModel().selectedRows()
        if not selected:
            return []
        resultado = []
        for idx in selected:
            r = idx.row()
            data = {}
            for c in range(self.tbl.columnCount()):
                h = self.tbl.horizontalHeaderItem(c)
                cell = self.tbl.item(r, c)
                if h:
                    data[h.text()] = cell.text() if cell else ""
            resultado.append(data)
        return resultado

    # ------------------------------------------------------------------
    def realizar_selecionados(self):
        if self.driver is None:
            QMessageBox.warning(self, "Navegador indisponível", "Gere o dashboard novamente.")
            return

        rows = self._linhas_selecionadas()
        rows_validas = [r for r in rows if r.get("__METODO__")]
        if not rows_validas:
            QMessageBox.warning(self, "Seleção inválida",
                "Selecione itens válidos (não marcados em amarelo).")
            return

        reply = QMessageBox.question(
            self, "Confirmar realização",
            f"Realizar etapa para {len(rows_validas)} item(ns) selecionado(s)?\n\n"
            "Essa ação altera o status no myLIMS.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        erros = []
        registros_hist = []
        realizados_keys: set = set()

        for row in rows_validas:
            sample_id = row.get("__ID_AMOSTRA__") or row.get("ID Amostra", "")
            metodo = row.get("__METODO__") or row.get("Método", "")
            chave = (str(sample_id).strip(), norm(metodo))
            if chave in realizados_keys:
                continue

            try:
                _aguardar_e_confirmar(self.driver, timeout=2)
                self.log(f"Realizando ID {sample_id} | {metodo}")
                self._realizar_um_item(str(sample_id), str(metodo))
                self.log(f"✓ OK: ID {sample_id} | {metodo}")
                realizados_keys.add(chave)

                registros_hist.append({
                    "Data Processamento": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                    "ID Amostra": sample_id,
                    "Matriz": row.get("Matriz", ""),
                    "CA": row.get("CA", ""),
                    "Preparo": row.get("Preparo", ""),
                    "Método": metodo,
                    "Status": "Realizado",
                    "Observação": "",
                })
                self._remover_linha_tabela(sample_id, metodo)

            except Exception as e:
                msg_err = f"ID {sample_id} | {metodo}: {e}"
                self.log(f"ERRO: {msg_err}")
                erros.append(msg_err)
                registros_hist.append({
                    "Data Processamento": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                    "ID Amostra": sample_id,
                    "Matriz": row.get("Matriz", ""),
                    "CA": row.get("CA", ""),
                    "Preparo": row.get("Preparo", ""),
                    "Método": metodo,
                    "Status": "Erro",
                    "Observação": str(e),
                })

        if registros_hist:
            try:
                gravar_historico(registros_hist)
                self.log(f"Histórico: {len(registros_hist)} registro(s) em {ARQ_HISTORICO}")
            except Exception as e:
                self.log(f"Aviso: falha ao gravar histórico: {e}")

        if erros:
            QMessageBox.warning(self, "Concluído com erros", "\n".join(erros[:10]))
        else:
            QMessageBox.information(self, "Concluído", "Itens realizados e histórico atualizado.")

    def _remover_linha_tabela(self, sample_id: str, metodo: str):
        col_id = col_met = -1
        for c in range(self.tbl.columnCount()):
            h = self.tbl.horizontalHeaderItem(c)
            if h and h.text() == "__ID_AMOSTRA__":
                col_id = c
            if h and h.text() == "__METODO__":
                col_met = c

        para_remover = []
        for r in range(self.tbl.rowCount()):
            id_c = self.tbl.item(r, col_id) if col_id >= 0 else None
            met_c = self.tbl.item(r, col_met) if col_met >= 0 else None
            if (id_c and met_c
                    and id_c.text().strip() == str(sample_id).strip()
                    and norm(met_c.text()) == norm(metodo)):
                para_remover.append(r)

        for r in reversed(para_remover):
            self.tbl.removeRow(r)

    # ------------------------------------------------------------------
    def _realizar_um_item(self, sample_id: str, metodo: str):
        driver = self.driver
        wait = WebDriverWait(driver, 45)

        driver.get(GRID_URL)

        # Preenche filtro Id
        xpaths_id = [
            "//label[normalize-space()='Id']/following::input[1]",
            "//*[normalize-space()='Id']/following::input[1]",
            "//input[@name='Id']",
            "//input[contains(@id,'Id')]",
        ]
        campo_id = None
        for xp in xpaths_id:
            try:
                el = wait.until(EC.element_to_be_clickable((By.XPATH, xp)))
                if el.is_displayed():
                    campo_id = el
                    break
            except Exception:
                pass
        if campo_id is None:
            raise RuntimeError("Campo de filtro 'Id' não encontrado.")

        campo_id.click()
        campo_id.send_keys(Keys.CONTROL, "a")
        campo_id.send_keys(Keys.BACKSPACE)
        campo_id.send_keys(sample_id)

        # Clica Pesquisar
        for xp in [
            "//button[contains(normalize-space(.),'Pesquisar')]",
            "//*[self::button or self::a][contains(normalize-space(.),'Pesquisar')]",
        ]:
            try:
                btn = wait.until(EC.element_to_be_clickable((By.XPATH, xp)))
                driver.execute_script("arguments[0].click();", btn)
                break
            except Exception:
                pass

        # Aguarda linha aparecer
        def linha_carregada(_d):
            trs = _d.find_elements(By.XPATH, "//table//tbody//tr | //div[contains(@class,'k-grid-content')]//tr")
            textos = [tr.text or "" for tr in trs]
            return _linha_presente(textos, sample_id, metodo)

        wait.until(linha_carregada)

        # Seleciona linha
        trs = driver.find_elements(By.XPATH, "//table//tbody//tr | //div[contains(@class,'k-grid-content')]//tr")
        textos, trs_val = [], []
        for tr in trs:
            try:
                textos.append(tr.text or "")
                trs_val.append(tr)
            except Exception:
                continue

        idx = _escolher_linha(textos, sample_id, metodo)
        tr = trs_val[idx]
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", tr)
        time.sleep(0.2)
        tr.click()

        # 1) Realizar
        _clicar_btn(driver, ["Realizar"], timeout=30)

        # 2) Modal intermediário (ex.: prazo vencido)
        tipo = _aguardar_e_confirmar(driver, timeout=4)
        if tipo:
            self.log("Modal intermediário confirmado.")

        # 3) Realizar Etapa
        url_antes = driver.current_url
        _clicar_com_confirmacoes(driver, ["Realizar Etapa"], timeout=75)

        # 4) Confirmação final
        tipo = _aguardar_e_confirmar(driver, timeout=15)
        if tipo == "sucesso":
            self.log("Modal de sucesso confirmado.")
            return
        if tipo:
            self.log("Confirmação final realizada.")

        def etapa_finalizada(_d):
            if _d.current_url != url_antes:
                return True
            for xp in _xpaths_botao("Realizar Etapa"):
                for b in _d.find_elements(By.XPATH, xp):
                    try:
                        if b.is_displayed() and b.is_enabled():
                            return False
                    except Exception:
                        continue
            return True

        WebDriverWait(driver, 30).until(etapa_finalizada)
        tipo = _aguardar_e_confirmar(driver, timeout=5)
        if tipo == "sucesso":
            self.log("Modal de sucesso confirmado.")

    # ------------------------------------------------------------------
    def closeEvent(self, event):
        encerrar_driver(self.driver)
        self.driver = None
        if self.worker:
            encerrar_driver(self.worker.driver)
            self.worker.driver = None
        event.accept()


# ---------------------------------------------------------------------------
# Criação de planilhas modelo
# ---------------------------------------------------------------------------

def _criar_planilha_entrada():
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Entrada"

    lado = Side(style="thin")
    borda = Border(left=lado, right=lado, top=lado, bottom=lado)
    fill_h = PatternFill("solid", fgColor="1F4E79")
    font_h = Font(bold=True, color="FFFFFF", size=11)
    alinha_c = Alignment(horizontal="center", vertical="center")

    cab = ["ID Amostra", "Matriz", "CA", "Preparo"]
    for c, txt in enumerate(cab, 1):
        cell = ws.cell(row=1, column=c, value=txt)
        cell.fill = fill_h; cell.font = font_h
        cell.alignment = alinha_c; cell.border = borda

    fill_ex = PatternFill("solid", fgColor="D9E1F2")
    exemplos = [
        (12345, "Água", "CA-2024-001", "A"),
        (12346, "Solo", "CA-2024-002", "B"),
        (12347, "Efluente", "CA-2024-003", "A"),
    ]
    for r, vals in enumerate(exemplos, 2):
        for c, v in enumerate(vals, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.fill = fill_ex; cell.border = borda
            cell.alignment = Alignment(horizontal="center")

    # Instruções
    ws.cell(row=1, column=6, value="INSTRUÇÕES").font = Font(bold=True)
    instrucoes = [
        "ID Amostra: número do myLIMS.",
        "Matriz: Água, Solo, Efluente, etc.",
        "CA: código do Controle Analítico (opcional).",
        "Preparo: A, B, C, D ou E (conforme Metodos_Metais.xlsx).",
        "  Preparo A → baixa em Dureza, Metais Totais I, II, etc.",
        "  Preparo B → baixa em Metais Dissolvidos I, II, etc.",
        "  Preparo C → baixa em Mercúrio Dissolvido, etc.",
        "  Preparo D → baixa em Mercúrio Total, etc.",
        "  Preparo E → baixa em Cromo Hexavalente, etc.",
        "Salve antes de carregar no app.",
    ]
    for i, txt in enumerate(instrucoes, 2):
        ws.cell(row=i, column=6, value=txt).font = Font(italic=True, color="595959")

    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 10
    ws.column_dimensions["E"].width = 4
    ws.column_dimensions["F"].width = 60
    ws.row_dimensions[1].height = 22
    wb.save(ARQ_ENTRADA)


def _criar_historico_vazio():
    if os.path.exists(ARQ_HISTORICO):
        return
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Histórico"
    lado = Side(style="thin")
    borda = Border(left=lado, right=lado, top=lado, bottom=lado)
    fill_h = PatternFill("solid", fgColor="375623")
    font_h = Font(bold=True, color="FFFFFF", size=11)
    cab = ["Data Processamento", "ID Amostra", "Matriz", "CA", "Preparo", "Método", "Status", "Observação"]
    for c, txt in enumerate(cab, 1):
        cell = ws.cell(row=1, column=c, value=txt)
        cell.fill = fill_h; cell.font = font_h
        cell.alignment = Alignment(horizontal="center"); cell.border = borda
    for c, larg in enumerate([22, 14, 14, 18, 10, 42, 14, 40], 1):
        ws.column_dimensions[get_column_letter(c)].width = larg
    ws.row_dimensions[1].height = 22
    wb.save(ARQ_HISTORICO)


# ---------------------------------------------------------------------------
def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
