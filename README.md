<div align="center">

<img src="docs/marketdesk.svg" alt="MarketDesk logo" width="96">

# MarketDesk Backend

**The API for MarketDesk, a personal investing and stock research workspace.**

![Version v2.11.0](https://img.shields.io/badge/Version-v2.11.0-1fa968?style=for-the-badge)

</div>

## 🧰 Tech stack

**API**

![Python](https://img.shields.io/badge/Python_3.14-3776ab?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI_0.165-009688?logo=fastapi&logoColor=white)
![Uvicorn](https://img.shields.io/badge/Uvicorn_0.55-1f6f8b?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNMTQgMSA0IDE0aDZsLTEgOSAxMS0xNGgtN3oiLz48L3N2Zz4%3D)
![Pydantic](https://img.shields.io/badge/Pydantic_2-e92063?logo=pydantic&logoColor=white)

**Data and security**

![PostgreSQL](https://img.shields.io/badge/PostgreSQL_18-4169e1?logo=postgresql&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy_2-d71f00?logo=sqlalchemy&logoColor=white)
![Psycopg](https://img.shields.io/badge/Psycopg_3-31578a?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNMTIgMkM3IDIgMyAzLjggMyA2djEyYzAgMi4yMDAgNCA0IDkgNHM5LTEuODAwIDktNFY2YzAtMi4yMDAtNC00LTktNHptMCAyYzQuMjAwIDAgNyAxLjMwMCA3IDJzLTIuODAwIDItNyAyLTctMS4zMDAtNy0yIDIuODAwLTIgNy0yek01IDguNzAwQzYuNzAwIDkuNTAwIDkuMjAwIDEwIDEyIDEwczUuMzAwLS41IDctMS4zMDBWMTJjMCAuNy0yLjgwMCAyLTcgMnMtNy0xLjMwMC03LTJ6bTAgNkM2LjcwMCAxNS41MDAgOS4yMDAgMTYgMTIgMTZzNS4zMDAtLjUgNy0xLjMwMFYxOGMwIC43LTIuODAwIDItNyAycy03LTEuMzAwLTctMnoiLz48L3N2Zz4%3D)
![argon2-cffi](https://img.shields.io/badge/argon2--cffi_25-5a4a78?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNMTIgMWE2IDYgMCAwIDAtNiA2djNINHYxM2gxNlYxMGgtMlY3YTYgNiAwIDAgMC02LTZ6bTAgMi41MDBBMy41MDAgMy41MDAgMCAwIDEgMTUuNTAwIDd2M2gtN1Y3QTMuNTAwIDMuNTAwIDAgMCAxIDEyIDMuNTAwek0xMC44MDAgMTRoMi40MDB2NWgtMi40MDB6Ii8%2BPC9zdmc%2B)
![PyNaCl](https://img.shields.io/badge/PyNaCl_1.6-35604a)

**Local AI**

![Ollama](https://img.shields.io/badge/Ollama-222222?logo=ollama&logoColor=white)
![Qwen3.5 9B](https://img.shields.io/badge/Qwen3.5_9B-5a3fd6?logo=qwen&logoColor=white)
![Nimble v3 9B](https://img.shields.io/badge/Nimble_v3_9B-35604a?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNOCAxaDJ2NGg0VjFoMnY0aDN2M2g0djJoLTR2NGg0djJoLTR2M2gtM3Y0aC0ydi00aC00djRIOHYtNEg1di0zSDF2LTJoNHYtNEgxVjhoNFY1aDN6bS0xIDZ2MTBoMTBWN3ptMyAzaDR2NGgtNHoiLz48L3N2Zz4%3D)

**Reports and images**

![pdfplumber](https://img.shields.io/badge/pdfplumber_0.11-8c3b2e?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNNSAxaDEwbDUgNXYxN0g1em05IDJIN3YxOGgxMVY3aC00ek05IDExaDd2Mkg5em0wIDRoN3YySDl6Ii8%2BPC9zdmc%2B)
![Pillow](https://img.shields.io/badge/Pillow_13-3b5f7a?logo=data:image/svg%2bxml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNMiAzaDIwdjE4SDJ6bTIgMnYxMWw1LTUgNCA0IDItMiA1IDVWNXptMTEuNTAwIDEuNTAwYTIgMiAwIDEgMSAwIDQgMiAyIDAgMCAxIDAtNHoiLz48L3N2Zz4%3D)

Tech logos from [Simple Icons](https://simpleicons.org/). Tools without a logo there have a plain symbol.

## 📚 Guides

- [Google Drive sync, backup and restore](docs/google-drive-sync.md)
