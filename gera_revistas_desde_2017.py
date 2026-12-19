"""Gera data/revistas_desde_2017.xlsx, a planilha de pontuacao lida pelo app.

- Toda revista com artigo de algum docente (permanente ou colaborador) de 2017 em diante.
- Percentil CiteScore buscado na hora na API do Scopus (chave em ~/.elsevier_key.txt):
  melhor percentil entre as categorias, ano completo mais recente.
- Uma linha por ISSN: impresso e online da mesma revista ficam em linhas separadas,
  para o app achar o artigo pelo ISSN que o docente usou.
- JIF Percentile da Web of Science lido das exportacoes do JCR salvas em jcr/ (uma por
  categoria); vale o maior entre as categorias.
- Regra do PGCM: pontua pelo maior percentil, Scopus ou WoS (coluna fonte_escolhida).
- Todos os ISSNs da mesma revista recebem a mesma classificacao: o melhor percentil do
  grupo; octil = 8 - floor(percentil / 12.5); qualis = Octil_1..8 -> A1..B4; sem dado -> C.
- Nome e qualis_anterior vem da qualis_final; revista fora dela usa o nome do Lattes.

Uso: python gera_revistas_desde_2017.py           (consulta todos os ISSNs no Scopus)
     python gera_revistas_desde_2017.py --cache   (reusa a ultima consulta; so ISSNs novos)
"""
import math
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup

ANO_MINIMO = 2017
SAIDA = os.path.join("data", "revistas_desde_2017.xlsx")
CONFERENCIA = os.path.join("revistas_desde_2017", "conferencia_revistas_desde_2017.xlsx")
CACHE_SCOPUS = Path("revistas_desde_2017") / "cache_scopus.csv"
KEY = Path.home().joinpath(".elsevier_key.txt").read_text().strip()
URL = "https://api.elsevier.com/content/serial/title"
# ISSNs que o Lattes exporta para a mesma revista mas que nada no Scopus/nome liga
EQUIVALENTES = {"3086-3910": "1806-3756"}  # JBP (ver observacao na qualis_final)
# nomes errados na qualis_final (conferido pelo DOI dos artigos)
NOMES_CORRIGIDOS = {"2688-6146": "eJHaem",  # nao e a European Journal of Haematology (DOI 10.1002/jha2)
                    "2471-2531": "PAIN Reports"}  # qualis_final traz "INAUGURAL REVIEW SERIES"
# revistas que o Scopus cadastra com outro ISSN (ISSN do Lattes -> ISSN no Scopus)
ISSN_NO_SCOPUS = {
    "1678-7099": "0100-3984",  # Radiologia Brasileira
    "1676-0611": "1678-6424",  # Biota Neotropica
    "1980-5438": "0103-5665",  # Psicologia Clinica (PUC-Rio)
    "3025-4796": "2158-8333",  # Innovations in Clinical Neuroscience (ISSN nao confirmado)
}
OCTIL_PARA_QUALIS = {f"Octil_{i}": q for i, q in enumerate(["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4"], 1)}


def octil(p):
    return f"Octil_{min(8, max(1, 8 - math.floor(p / 12.5)))}"


def melhor_percentil(entry):
    """Melhor percentil entre as categorias no ano CiteScore completo mais recente."""
    anos = entry.get("citeScoreYearInfoList", {}).get("citeScoreYearInfo", [])
    for ano in sorted(anos, key=lambda a: a["@year"], reverse=True):
        if ano.get("@status") != "Complete":
            continue
        ranks = [r for info in ano.get("citeScoreInformationList", [])
                 for ci in info.get("citeScoreInfo", [])
                 for r in ci.get("citeScoreSubjectRank", [])]
        if ranks:
            return int(max(ranks, key=lambda r: int(r["percentile"]))["percentile"])
    return None


def consulta_scopus(issns):
    """ISSN -> (titulo, percentil ou None, status). Para com erro se a API falhar."""
    res = {}
    issns = sorted(issns)
    for i in range(0, len(issns), 25):
        lote = issns[i:i + 25]
        resp = requests.get(URL, params={"issn": ",".join(lote), "view": "CITESCORE"},
                            headers={"X-ELS-APIKey": KEY, "Accept": "application/json"}, timeout=60)
        if resp.status_code != 404:
            resp.raise_for_status()
        entries = [] if resp.status_code == 404 else resp.json()["serial-metadata-response"].get("entry", [])
        achados = {e[k].upper(): e for e in entries for k in ("prism:issn", "prism:eIssn") if e.get(k)}
        for issn in lote:
            e = achados.get(issn.replace("-", "")) or achados.get(issn)
            p = melhor_percentil(e) if e else None
            res[issn] = (e.get("dc:title") if e else None, p,
                         "ok" if p is not None else ("Sem CiteScore" if e else "Não encontrada no Scopus"))
        time.sleep(0.4)  # limite da API: ~3 consultas/s
    return res


# --- Artigos dos curriculos ---
artigos = []
for pasta in ["permanentes", "colaboradores"]:
    for arq in os.listdir(pasta):
        if not arq.endswith((".html", ".htm")):
            continue
        with open(os.path.join(pasta, arq), encoding="latin-1") as f:
            soup = BeautifulSoup(f.read(), "html.parser")  # lxml trunca alguns curriculos
        for art in soup.select("#artigos-completos .artigo-completo"):
            cvuri = art.select_one("span.citacoes, span.citado")
            ano = art.select_one("span.informacao-artigo[data-tipo-ordenacao='ano']")
            if not cvuri or not ano:
                continue
            m = re.search(r"(?<=issn=)([A-Za-z0-9]{4})([A-Za-z0-9]{4})", cvuri.get("cvuri", ""))
            revista = re.search(r"(?<=nomePeriodico=).+$", cvuri.get("cvuri", ""))
            artigos.append({
                "ISSN": f"{m.group(1)}-{m.group(2)}".upper() if m else None,
                "Revista_Lattes": revista.group(0).strip() if revista else None,
                "Ano": pd.to_numeric(ano.get_text(strip=True), errors="coerce"),
            })

art = pd.DataFrame(artigos)
recentes = art[(art["Ano"] >= ANO_MINIMO) & art["ISSN"].notna()]
uso = recentes["ISSN"].value_counts()

# --- Uma linha por ISSN usado; dados de nome vem da qualis_final ---
qualis = pd.read_excel(os.path.join("data", "qualis_final.xlsx"))
qualis = qualis.rename(columns={"Unnamed: 4": "observacao", "qualis": "qualis_original"})
# a qualis_final tem ISSNs repetidos; usa a primeira ocorrencia
qualis = qualis.drop_duplicates("ISSN")[["ISSN", "nome", "observacao", "qualis_anterior", "qualis_original"]]
df = pd.DataFrame({"ISSN": uso.index}).merge(qualis, on="ISSN", how="left")
df["na_qualis_final"] = df["ISSN"].isin(qualis["ISSN"])
nome_lattes = recentes.groupby("ISSN")["Revista_Lattes"].agg(lambda s: s.mode().iat[0])
df["nome"] = df["ISSN"].map(NOMES_CORRIGIDOS).fillna(df["nome"]).fillna(df["ISSN"].map(nome_lattes))

# --- Percentil no Scopus ---
df["issn_consulta"] = df["ISSN"].map(ISSN_NO_SCOPUS).fillna(df["ISSN"])
# --cache: reaproveita a ultima consulta e so pergunta a API pelos ISSNs novos
scopus = {}
if "--cache" in sys.argv and CACHE_SCOPUS.exists():
    c = pd.read_csv(CACHE_SCOPUS, dtype={"percentil": "Int64"})
    scopus = {r.ISSN: (None if pd.isna(r.titulo) else r.titulo, None if pd.isna(r.percentil) else int(r.percentil),
                       r.status) for r in c.itertuples()}
faltam = set(df["issn_consulta"]) - set(scopus)
print(f"Consultando o Scopus: {len(faltam)} ISSNs ({len(scopus)} vindos do cache)")
scopus.update(consulta_scopus(faltam))
pd.DataFrame([(k, *v) for k, v in scopus.items()], columns=["ISSN", "titulo", "percentil", "status"]).to_csv(
    CACHE_SCOPUS, index=False, encoding="utf-8-sig")
df["titulo_scopus"] = df["issn_consulta"].map(lambda i: scopus[i][0])
df["percentil"] = df["issn_consulta"].map(lambda i: scopus[i][1])
df["status_scopus"] = df["issn_consulta"].map(lambda i: scopus[i][2])
outro = df["ISSN"] != df["issn_consulta"]
df.loc[outro, "observacao"] = "percentil do Scopus pelo ISSN " + df.loc[outro, "issn_consulta"]

# --- Agrupa ISSNs da mesma revista (impresso x online) ---
SUFIXOS = r"\((ONLINE|IMPRESSO|PRINT|ELECTRONIC|ELETRONICO|EN LINEA|EM LINHA|INTERNET|CD-ROM|TESTO STAMPATO|ED\. IMPRESSA)[^)]*\)"


def normaliza(nome):
    s = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode().upper()
    s = re.sub(SUFIXOS, "", s)
    s = re.sub(r"\b(ONLINE|IMPRESSO|PRINT)\b", "", s)
    s = re.sub(r"^THE ", "", s.replace("&", "AND"))
    return re.sub(r"[^A-Z0-9]", "", s)


df["nome_norm"] = df["nome"].map(normaliza)
pai = {i: i for i in df["ISSN"]}


def raiz(i):
    while pai[i] != i:
        i = pai[i]
    return i


def titulos(r):
    membros = [x for x in pai if raiz(x) == r]
    return set(df.loc[df["ISSN"].isin(membros), "titulo_scopus"].dropna())


# 1) mesmo titulo no Scopus
for _, g in df.dropna(subset=["titulo_scopus"]).groupby("titulo_scopus"):
    for i in g["ISSN"].iloc[1:]:
        pai[raiz(i)] = raiz(g["ISSN"].iloc[0])
# 2) mesmo nome normalizado, se o Scopus nao disser que sao revistas diferentes
for _, g in df.groupby("nome_norm"):
    for i in g["ISSN"].iloc[1:]:
        a, b = raiz(g["ISSN"].iloc[0]), raiz(i)
        if a != b and len(titulos(a) | titulos(b)) <= 1:
            pai[b] = a
# 3) equivalencias manuais
for i, j in EQUIVALENTES.items():
    if i in pai and j in pai:
        pai[raiz(i)] = raiz(j)

df["grupo"] = df["ISSN"].map(raiz)
df["ISSNs_todos"] = df.groupby("grupo")["ISSN"].transform(lambda s: "; ".join(sorted(s)))
df["artigos_neste_ISSN"] = df["ISSN"].map(uso)
df["n_artigos_2017"] = df.groupby("grupo")["artigos_neste_ISSN"].transform("sum")

# --- Classificacao unica por revista: melhor percentil do grupo ---
ordem_status = {"ok": 0, "Sem CiteScore": 1, "Não encontrada no Scopus": 2}
ref = (df.assign(_s=df["status_scopus"].map(ordem_status))
       .sort_values(["percentil", "_s", "artigos_neste_ISSN"], ascending=[False, True, False], na_position="last")
       .drop_duplicates("grupo").set_index("grupo"))
p = df["grupo"].map(ref["percentil"])
df["scopus_revisado"] = p / 100
df["octil_revisado"] = p.map(lambda x: octil(x) if pd.notna(x) else None).fillna(df["grupo"].map(ref["status_scopus"]))

# --- Web of Science: JIF Percentile das exportacoes do JCR em jcr/ (uma por categoria) ---
jcr = []
for arq in sorted(Path("jcr").glob("*.xls*")):
    t = pd.read_excel(arq, header=2)
    t = t[t["Category"].notna()]
    for col in ("ISSN", "eISSN"):
        jcr.append(t[[col, "JIF Percentile", "Category"]].rename(columns={col: "ISSN"}))
jcr = pd.concat(jcr) if jcr else pd.DataFrame(columns=["ISSN", "JIF Percentile", "Category"])
jcr["JIF Percentile"] = pd.to_numeric(jcr["JIF Percentile"], errors="coerce")
jcr = (jcr.dropna(subset=["ISSN", "JIF Percentile"]).assign(ISSN=lambda t: t["ISSN"].str.upper())
       .sort_values("JIF Percentile", ascending=False).drop_duplicates("ISSN").set_index("ISSN"))
df["_wos"] = df["ISSN"].map(jcr["JIF Percentile"])
df["_cat_wos"] = df["ISSN"].map(jcr["Category"])
ref_wos = df.sort_values("_wos", ascending=False, na_position="last").drop_duplicates("grupo").set_index("grupo")
pw = df["grupo"].map(ref_wos["_wos"])
df["percentil_wos"] = pw / 100
df["categoria_wos"] = df["grupo"].map(ref_wos["_cat_wos"]).where(pw.notna())
df["octil_wos"] = pw.map(lambda x: octil(x) if pd.notna(x) else None)

# --- Pontua pelo maior percentil (Scopus ou WoS), regra do PGCM ---
final = pd.concat([p, pw], axis=1).max(axis=1)
df["fonte_escolhida"] = None
df.loc[p.notna() & (pw.isna() | (p > pw)), "fonte_escolhida"] = "Scopus"
df.loc[pw.notna() & (p.isna() | (pw > p)), "fonte_escolhida"] = "WoS"
df.loc[p.notna() & pw.notna() & (p == pw), "fonte_escolhida"] = "Scopus = WoS"
df["octil_final"] = final.map(lambda x: octil(x) if pd.notna(x) else None)
df["qualis"] = df["octil_final"].map(OCTIL_PARA_QUALIS).fillna("C")

colunas = ["ISSN", "nome", "qualis", "observacao", "scopus_revisado", "octil_revisado",
           "percentil_wos", "categoria_wos", "octil_wos", "fonte_escolhida", "octil_final",
           "qualis_anterior", "ISSNs_todos", "n_artigos_2017"]
saida = df.sort_values(["nome_norm", "ISSN"])
saida[colunas].to_excel(SAIDA, index=False)

# --- Planilha de conferencia ---
mesclados = saida[saida["grupo"].duplicated(keep=False)]
mudou = saida[saida["na_qualis_final"] & (saida["qualis_original"].fillna("vazio") != saida["qualis"])]
fora = saida[~saida["na_qualis_final"]]
os.makedirs(os.path.dirname(CONFERENCIA), exist_ok=True)
with pd.ExcelWriter(CONFERENCIA) as w:
    mesclados[["ISSNs_todos", "ISSN", "nome", "titulo_scopus", "artigos_neste_ISSN", "qualis_original",
               "qualis", "octil_revisado", "scopus_revisado"]].to_excel(w, sheet_name="ISSNs_mesclados", index=False)
    mudou[["ISSN", "nome", "qualis_original", "qualis", "octil_revisado", "scopus_revisado",
           "artigos_neste_ISSN"]].to_excel(w, sheet_name="qualis_alterado", index=False)
    fora[["ISSN", "nome", "qualis", "octil_revisado", "titulo_scopus",
          "artigos_neste_ISSN"]].to_excel(w, sheet_name="fora_da_qualis_final", index=False)

print(f"Artigos {ANO_MINIMO}+: {len(recentes)} | ISSNs distintos: {len(uso)}")
print(f"Linhas (ISSNs) na planilha: {len(saida)} | revistas: {saida['grupo'].nunique()}")
print(f"Com percentil no Scopus: {saida['scopus_revisado'].notna().sum()} ISSNs")
print(f"Revistas com mais de um ISSN: {mesclados['grupo'].nunique()}")
print(f"ISSNs fora da qualis_final (incluidos pelo nome do Lattes): {len(fora)}")
print(f"Arquivos JCR lidos: {len(list(Path('jcr').glob('*.xls*')))} | ISSNs com percentil WoS: {saida['percentil_wos'].notna().sum()}")
print("Fonte do percentil usado:", saida["fonte_escolhida"].value_counts().to_dict())
