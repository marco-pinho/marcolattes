"""Confere no Scopus (API Serial Title) o percentil de cada ISSN de data/revistas_desde_2017.xlsx.

Mesma regra do scopus_percentil.py de 6/12: melhor percentil entre as categorias, ano
CiteScore completo mais recente; octil = 8 - floor(percentil / 12.5), limitado a 1..8.
So le: grava o resultado em revistas_desde_2017/conferencia_scopus.xlsx.
"""
import math
import time
from pathlib import Path

import pandas as pd
import requests

PLANILHA = Path("data/revistas_desde_2017.xlsx")
SAIDA = Path("revistas_desde_2017/conferencia_scopus.xlsx")
KEY = Path.home().joinpath(".elsevier_key.txt").read_text().strip()
URL = "https://api.elsevier.com/content/serial/title"


def octil(p):
    return f"Octil_{min(8, max(1, 8 - math.floor(p / 12.5)))}"


def melhor_percentil(entry):
    anos = entry.get("citeScoreYearInfoList", {}).get("citeScoreYearInfo", [])
    for ano in sorted(anos, key=lambda a: a["@year"], reverse=True):
        if ano.get("@status") != "Complete":
            continue
        ranks = [r for info in ano.get("citeScoreInformationList", [])
                 for ci in info.get("citeScoreInfo", [])
                 for r in ci.get("citeScoreSubjectRank", [])]
        if ranks:
            best = max(ranks, key=lambda r: int(r["percentile"]))
            nomes = {c["@code"]: c["$"] for c in entry.get("subject-area", [])}
            return ano["@year"], int(best["percentile"]), nomes.get(best["subjectCode"], best["subjectCode"])
    return None


df = pd.read_excel(PLANILHA)
issns = sorted(df["ISSN"].str.upper().unique())
linhas = []
for i in range(0, len(issns), 25):
    lote = issns[i:i + 25]
    resp = requests.get(URL, params={"issn": ",".join(lote), "view": "CITESCORE"},
                        headers={"X-ELS-APIKey": KEY, "Accept": "application/json"}, timeout=60)
    if resp.status_code == 404:
        entries = []
    else:
        resp.raise_for_status()
        entries = resp.json()["serial-metadata-response"].get("entry", [])
    achados = {e[k].upper(): e for e in entries for k in ("prism:issn", "prism:eIssn") if e.get(k)}
    for issn in lote:
        e = achados.get(issn)
        mp = melhor_percentil(e) if e else None
        linhas.append({"ISSN": issn, "titulo_scopus_api": e.get("dc:title") if e else None,
                       "ano_api": mp[0] if mp else None, "percentil_api": mp[1] if mp else None,
                       "categoria_api": mp[2] if mp else None,
                       "status_api": "ok" if mp else ("sem CiteScore" if e else "não encontrada")})
    print(f"{min(i + 25, len(issns))}/{len(issns)} | cota restante: {resp.headers.get('X-RateLimit-Remaining')}")
    time.sleep(0.4)

api = pd.DataFrame(linhas)
c = df.merge(api, on="ISSN", how="left")
c["percentil_planilha"] = (c["scopus_revisado"] * 100).round()
# a planilha usa o melhor percentil do grupo de ISSNs da revista: compara no mesmo nivel
c["percentil_api_revista"] = c.groupby("ISSNs_todos")["percentil_api"].transform("max")
c["octil_api_revista"] = c["percentil_api_revista"].map(lambda p: octil(p) if pd.notna(p) else None)


def situacao(r):
    if pd.isna(r["percentil_api_revista"]):
        return "ok (sem dado nos dois)" if pd.isna(r["percentil_planilha"]) else "Scopus sem dado hoje"
    if pd.isna(r["percentil_planilha"]):
        return "planilha sem dado, Scopus tem"
    if r["octil_api_revista"] != r["octil_revisado"]:
        return "OCTIL DIFERENTE"
    if r["percentil_api_revista"] != r["percentil_planilha"]:
        return "percentil difere, mesmo octil"
    return "ok"


c["situacao"] = c.apply(situacao, axis=1)
cols = ["situacao", "ISSN", "nome", "ISSNs_todos", "n_artigos_2017", "qualis", "octil_revisado",
        "percentil_planilha", "percentil_api", "percentil_api_revista", "octil_api_revista",
        "ano_api", "categoria_api", "titulo_scopus_api", "status_api"]
SAIDA.parent.mkdir(exist_ok=True)
c[cols].sort_values(["situacao", "nome"]).to_excel(SAIDA, index=False)
print(c["situacao"].value_counts().to_string())
print(f"Salvo em {SAIDA}")
