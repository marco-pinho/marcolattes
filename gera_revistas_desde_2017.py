"""Gera data/revistas_desde_2017.xlsx, a planilha de pontuacao lida pelo app.

- So revistas com artigo de algum docente (permanente ou colaborador) de 2017 em diante.
- Uma linha por ISSN: impresso e online da mesma revista ficam em linhas separadas,
  para o app achar o artigo pelo ISSN que o docente usou.
- Todos os ISSNs da mesma revista recebem a mesma classificacao: o melhor percentil
  CiteScore (scopus_revisado) do grupo; qualis = octil (Octil_1..8 -> A1..B4; sem dado -> C).
"""
import math
import os
import re
import unicodedata

import pandas as pd
from bs4 import BeautifulSoup

ANO_MINIMO = 2017
SAIDA = os.path.join("data", "revistas_desde_2017.xlsx")
CONFERENCIA = os.path.join("revistas_desde_2017", "conferencia_revistas_desde_2017.xlsx")
# ISSNs que o Lattes exporta para a mesma revista mas que nada no Scopus/nome liga
EQUIVALENTES = {"3086-3910": "1806-3756"}  # JBP (ver observacao na qualis_final)
# nomes errados na qualis_final (conferido pelo DOI dos artigos)
NOMES_CORRIGIDOS = {"2688-6146": "eJHaem"}  # nao e a European Journal of Haematology (DOI 10.1002/jha2)
# revistas que o Scopus cadastra com outro ISSN: percentil CiteScore conferido na API em 2026-12-17
# (planilha ISSN -> percentil, ISSN no Scopus)
PERCENTIL_OUTRO_ISSN = {
    "1678-7099": (42, "0100-3984"),  # Radiologia Brasileira, 2025
    "1676-0611": (43, "1678-6424"),  # Biota Neotropica, 2025
    "1980-5438": (11, "0103-5665"),  # Psicologia Clinica (PUC-Rio), 2022
    "3025-4796": (51, "2158-8333"),  # Innovations in Clinical Neuroscience, 2025 (ISSN nao confirmado)
}
OCTIL_PARA_QUALIS ={f"Octil_{i}": q for i, q in enumerate(["A1", "A2", "A3", "A4", "B1", "B2", "B3", "B4"], 1)}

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
                "ISSN": f"{m.group(1)}-{m.group(2)}" if m else None,
                "Revista_Lattes": revista.group(0).strip() if revista else None,
                "Ano": pd.to_numeric(ano.get_text(strip=True), errors="coerce"),
            })

art = pd.DataFrame(artigos)
recentes = art[(art["Ano"] >= ANO_MINIMO) & art["ISSN"].notna()]
uso = recentes["ISSN"].value_counts()

# --- Filtra a qualis_final ---
qualis = pd.read_excel(os.path.join("data", "qualis_final.xlsx"))
qualis = qualis.rename(columns={"Unnamed: 4": "observacao"}).drop(columns=["Unnamed: 8", "Unnamed: 9"])
# a qualis_final tem ISSNs repetidos; o app usa a primeira ocorrencia
df = qualis[qualis["ISSN"].isin(uso.index)].drop_duplicates("ISSN").copy()
df["nome"] = df["ISSN"].map(NOMES_CORRIGIDOS).fillna(df["nome"])

# --- Agrupa ISSNs da mesma revista (impresso x online) ---
scopus = pd.read_excel(os.path.join("revisao_scopus", "scopus_percentil.xlsx"), sheet_name="scopus")
df["titulo_scopus"] = df["ISSN"].map(scopus.drop_duplicates("ISSN").set_index("ISSN")["titulo_scopus"])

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

for issn, (p, issn_scopus) in PERCENTIL_OUTRO_ISSN.items():
    sel = df["ISSN"] == issn
    df.loc[sel, "scopus_revisado"] = p / 100
    df.loc[sel, "octil_revisado"] = f"Octil_{min(8, max(1, 8 - math.floor(p / 12.5)))}"
    df.loc[sel, "observacao"] = f"percentil do Scopus pelo ISSN {issn_scopus}"

# --- Classificacao unica por revista: melhor percentil do grupo ---
ref = (df.sort_values(["scopus_revisado", "artigos_neste_ISSN"], ascending=False, na_position="last")
       .drop_duplicates("grupo").set_index("grupo"))
df["qualis_original"] = df["qualis"]
df["scopus_revisado"] = df["grupo"].map(ref["scopus_revisado"])
df["octil_revisado"] = df["grupo"].map(ref["octil_revisado"])
df["qualis"] = df["octil_revisado"].map(OCTIL_PARA_QUALIS).fillna("C")

colunas = ["ISSN", "nome", "qualis", "observacao", "scopus_revisado",
           "octil_revisado", "qualis_anterior", "ISSNs_todos", "n_artigos_2017"]
saida = df.sort_values(["nome_norm", "ISSN"])
saida[colunas].to_excel(SAIDA, index=False)

# --- Planilha de conferencia ---
mesclados = saida[saida["grupo"].duplicated(keep=False)]
mudou = saida[saida["qualis_original"].fillna("vazio") != saida["qualis"]]
faltando = (recentes[~recentes["ISSN"].isin(qualis["ISSN"])]
            .groupby(["ISSN", "Revista_Lattes"]).size().reset_index(name="n_artigos"))
os.makedirs(os.path.dirname(CONFERENCIA), exist_ok=True)
with pd.ExcelWriter(CONFERENCIA) as w:
    mesclados[["ISSNs_todos", "ISSN", "nome", "titulo_scopus", "artigos_neste_ISSN", "qualis_original",
               "qualis", "octil_revisado", "scopus_revisado"]].to_excel(w, sheet_name="ISSNs_mesclados", index=False)
    mudou[["ISSN", "nome", "qualis_original", "qualis", "octil_revisado", "scopus_revisado",
           "artigos_neste_ISSN"]].to_excel(w, sheet_name="qualis_alterado", index=False)
    faltando.to_excel(w, sheet_name="sem_qualis_final", index=False)

print(f"Artigos {ANO_MINIMO}+: {len(recentes)} | ISSNs distintos: {len(uso)}")
print(f"Linhas (ISSNs) na planilha: {len(saida)} | revistas: {saida['grupo'].nunique()}")
print(f"Revistas com mais de um ISSN: {mesclados['grupo'].nunique()}")
print(f"ISSNs com qualis alterado em relacao a qualis_final: {len(mudou)}")
print(f"ISSNs sem correspondencia na qualis_final: {faltando['ISSN'].nunique()}")
