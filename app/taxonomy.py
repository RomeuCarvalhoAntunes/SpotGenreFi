"""Perfis aprovados. Os termos são evidências de faixa, nunca de artista."""

from dataclasses import dataclass, field
import unicodedata


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKD", value.casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


@dataclass
class Profile:
    id: str
    name: str
    languages: list[str]
    aliases: list[str]
    description: str
    parents: list[str] = field(default_factory=list)
    dominant: str | None = None


BR = ["pt-BR"]
EN = ["en"]
ELECTRONIC = ["en", "zxx"]

# Referências fornecidas explicitamente pelo usuário durante a especificação.
# Uma referência textual pede confirmação da gravação; uma URI identifica a faixa exata.
REFERENCES = [
    {
        "uri": "spotify:track:7KOlJ92bu51cltsD9KU5I7",
        "genre": "hiphop-rap-int",
        "language": "en",
    },
    {
        "uri": "spotify:track:7Bi0aRtNAdchLnVBPjDrcx",
        "genre": "hiphop-rap-int",
        "language": "en",
    },
    {"title": "Eu Te Devoro", "artist": "Djavan", "genre": "mpb", "language": "pt-BR"},
    {"title": "Se", "artist": "Djavan", "genre": "mpb", "language": "pt-BR"},
    {"title": "O Sol", "artist": "Vitor Kley", "genre": "pop-br", "language": "pt-BR"},
]

PROFILES = [
    Profile(
        "alternativa",
        "Alternativa",
        EN,
        ["alternative", "alternative rock", "alternativa"],
        "Estilo alternativo documentado na faixa. Folk e Indie herdam esta categoria.",
    ),
    Profile(
        "axe",
        "Axé",
        BR,
        ["axe", "axé music"],
        "Evidência específica de axé na gravação.",
    ),
    Profile(
        "blues-jazz",
        "Blues & Jazz",
        EN,
        ["blues", "jazz", "blues & jazz"],
        "Reúne blues e jazz com letra em inglês. Instrumentais seguem Instrumental.",
    ),
    Profile(
        "eletronica-int",
        "Eletrônica internacional",
        ELECTRONIC,
        ["electronic", "electronica", "edm", "electronic music"],
        "Eletrônica em inglês ou instrumental.",
    ),
    Profile(
        "eletronica-br",
        "Eletrônica nacional",
        BR,
        ["electronic", "electronica", "edm", "electronic music"],
        "Eletrônica com letra predominantemente em português brasileiro.",
    ),
    Profile(
        "forro",
        "Forró",
        BR,
        ["forro", "forró pé de serra", "baiao"],
        "Forró documentado na faixa. Xote é sua variação. Piseiro é principal independente.",
    ),
    Profile(
        "piseiro",
        "Piseiro",
        BR,
        ["piseiro", "pisadinha"],
        "Reúne Piseiro e Pisadinha como gênero principal independente.",
    ),
    Profile(
        "funk-br",
        "Funk nacional",
        BR,
        ["brazilian funk", "funk carioca", "baile funk", "funk brasileiro"],
        "Funk brasileiro identificado na própria gravação.",
    ),
    Profile(
        "latina",
        "Latina",
        ["es"],
        [],
        "Letra predominantemente em espanhol, abrangendo diferentes estilos.",
    ),
    Profile(
        "hiphop-rap-int",
        "Hip-hop & Rap internacional",
        EN,
        ["hip-hop", "hip hop", "hiphop", "rap", "trap"],
        "Reúne hip-hop, rap e trap em inglês. Referências editoriais: T-Shirt e The Real Slim Shady.",
    ),
    Profile(
        "mpb",
        "MPB",
        BR,
        ["mpb", "musica popular brasileira", "brazilian popular music"],
        "Referências confirmadas: Eu Te Devoro e Se…. Curadoria da Novabrasil, geração e trajetória apoiam a análise da faixa, sem corte de idade.",
    ),
    Profile(
        "pagode",
        "Pagode",
        BR,
        ["pagode", "pagode romantico"],
        "Pagode ligado à tradição do samba, incluindo vertentes românticas e contemporâneas. Pagode baiano requer revisão.",
    ),
    Profile(
        "pop-int",
        "Pop internacional",
        EN,
        ["pop", "dance pop", "synthpop", "pop music"],
        "Evidência específica de estilo pop na gravação em inglês.",
    ),
    Profile(
        "pop-br",
        "Pop nacional",
        BR,
        ["pop", "brazilian pop", "pop brasileiro", "pop music"],
        "Pop em português brasileiro. Referência confirmada: O Sol, do Vitor Kley.",
    ),
    Profile(
        "rap-br",
        "Rap nacional",
        BR,
        ["rap", "hip hop", "hip-hop", "brazilian hip hop", "rap nacional"],
        "Rap em português brasileiro. Trap nacional herda esta categoria.",
    ),
    Profile(
        "rb-soul",
        "R&B & Soul",
        EN,
        ["r&b", "rnb", "rhythm and blues", "soul", "neo soul"],
        "Reúne R&B e soul com letra em inglês.",
    ),
    Profile(
        "reggae",
        "Reggae",
        BR + EN,
        ["reggae", "roots reggae"],
        "Reggae em português brasileiro ou inglês. Espanhol segue Latina; instrumentais seguem Instrumental.",
    ),
    Profile(
        "rock-int",
        "Rock internacional",
        EN,
        ["rock", "hard rock", "classic rock", "rock and roll"],
        "Rock em inglês. Country rock internacional herda esta categoria.",
    ),
    Profile(
        "samba",
        "Samba",
        BR,
        ["samba", "samba de raiz", "samba cancao", "samba enredo"],
        "Samba identificado na gravação. Evidência específica de pagode direciona a Pagode.",
    ),
    Profile(
        "sertanejo",
        "Sertanejo",
        BR,
        ["sertanejo", "sertanejo universitario", "sertanejo raiz"],
        "Sertanejo identificado na gravação, com Modão, Eletronejo e Funknejo como subgêneros.",
    ),
    Profile(
        "soundtrack",
        "Soundtrack",
        ["*"],
        [],
        "Álbum identificado explicitamente como trilha de filme, série ou jogo. Qualquer idioma; prioridade sobre estilo.",
    ),
    Profile(
        "instrumental",
        "Instrumental",
        ["zxx"],
        [],
        "Ausência de letra confirmada. Soundtrack e eletrônica instrumental têm prioridade.",
    ),
    Profile(
        "folk",
        "Folk",
        EN,
        ["folk", "folk rock", "indie folk"],
        "Evidência de estilo folk na faixa. Conflitos com Indie requerem revisão.",
        ["alternativa"],
        "alternativa",
    ),
    Profile(
        "indie",
        "Indie",
        EN,
        ["indie", "indie rock", "indie pop"],
        "Evidência de estilo indie na faixa. Produção independente sozinha requer revisão.",
        ["alternativa"],
        "alternativa",
    ),
    Profile(
        "dubstep",
        "Dubstep",
        ELECTRONIC,
        ["dubstep", "brostep"],
        "Dubstep em inglês ou instrumental.",
        ["eletronica-int"],
        "eletronica-int",
    ),
    Profile(
        "trance",
        "Trance",
        ELECTRONIC,
        ["trance", "psytrance", "progressive trance"],
        "Trance em inglês ou instrumental.",
        ["eletronica-int"],
        "eletronica-int",
    ),
    Profile(
        "dance-int",
        "Dance internacional",
        ELECTRONIC,
        ["dance", "dance electronic", "eurodance", "dance music"],
        "Dance eletrônico em inglês ou instrumental. Conflitos com Pop seguem para revisão.",
        ["eletronica-int"],
        "eletronica-int",
    ),
    Profile(
        "dance-br",
        "Dance nacional",
        BR,
        ["dance", "dance electronic", "eurodance", "dance music"],
        "Dance eletrônico em português brasileiro.",
        ["eletronica-br"],
        "eletronica-br",
    ),
    Profile(
        "xote",
        "Xote",
        BR,
        ["xote"],
        "Variação específica do forró identificada na faixa.",
        ["forro"],
        "forro",
    ),
    Profile(
        "funkrap",
        "Funkrap",
        BR,
        ["funkrap", "funk rap"],
        "Fusão específica de funk brasileiro e rap.",
        ["funk-br", "rap-br"],
        "funk-br",
    ),
    Profile(
        "eletrofunk",
        "Eletrofunk",
        BR,
        ["eletrofunk", "eletro funk", "electrofunk brasileiro"],
        "Fusão específica de funk brasileiro e eletrônica.",
        ["funk-br", "eletronica-br"],
        "funk-br",
    ),
    Profile(
        "rock-br",
        "Rock nacional",
        BR,
        ["rock", "brazilian rock", "rock brasileiro", "rock nacional"],
        "Rock em português brasileiro, com MPB como pai aprovado.",
        ["mpb"],
        "mpb",
    ),
    Profile(
        "trap-br",
        "Trap nacional",
        BR,
        ["trap", "brazilian trap", "trap brasileiro"],
        "Trap em português brasileiro.",
        ["rap-br"],
        "rap-br",
    ),
    Profile(
        "country-rock-int",
        "Country rock internacional",
        EN,
        ["country rock", "country-rock"],
        "Fusão específica country rock na faixa.",
        ["rock-int"],
        "rock-int",
    ),
    Profile(
        "modao",
        "Modão",
        BR,
        ["modao", "classico sertanejo"],
        "Repertório clássico antigo, com referências e exceções sem ano rígido. Regravações recentes podem receber Modão.",
        ["sertanejo"],
        "sertanejo",
    ),
    Profile(
        "eletronejo",
        "Eletronejo",
        BR,
        ["eletronejo"],
        "Fusão documentada de sertanejo e eletrônica.",
        ["sertanejo"],
        "sertanejo",
    ),
    Profile(
        "funknejo",
        "Funknejo",
        BR,
        ["funknejo"],
        "Fusão documentada de sertanejo e funk.",
        ["sertanejo"],
        "sertanejo",
    ),
]
