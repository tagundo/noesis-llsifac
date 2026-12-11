# SIFAC Batch Extractor (QuickBMS GUI + 배치 도구)

SIFAC (*Love Live! School idol festival After school aCtivity*, PS4/Arcade)
의 **모델링·텍스처·라이브(모션)** 데이터를 QuickBMS로 한꺼번에, 그리고
**여러 개를 동시에** 추출하기 위한 도구입니다. 맥북에서 쉽게 쓰도록
더블클릭 실행 파일과 GUI를 제공합니다.

> Batch + GUI front-end for QuickBMS that extracts SIFAC models / textures /
> live(motion) data **in parallel**, with a Mac‑friendly double‑click launcher.

SIFAS 원본 엔진으로 곡을 이식할 때는 [SIFAS MV 이식 가이드](SIFAS_MV_WORKFLOW.md)의 음원 기준, 네이티브 댄스 번들, 카메라·립싱크·표정 타임라인, 무대 검증 절차를 따릅니다.

---

## 왜 더 빠른가 (Why it's faster)

QuickBMS 자체는 한 번에 파일 하나씩만 처리합니다. 기존 방식은 파일을
하나하나 손으로 여는 것이라 수천 개를 풀려면 매우 오래 걸립니다.
이 도구는 폴더 전체를 한 번에 스캔하고 **`--jobs` 개수만큼 QuickBMS를
동시에 실행**하며, 2단계(압축해제 → 아카이브 추출)를 자동으로 연결합니다.

```
1단계  .cmp (cmp\0, LZMA)  --LoveLive_CMP.bms-->  ARC 아카이브
2단계  ARC (ARC\0)         --LoveLive_PAC.bms-->  .bmarc(모델/모션) .btx(텍스처) 등
```

압축을 풀면 파일명이 그대로(`live_0001.cmp`) 남기 때문에, 이 도구는
**확장자가 아니라 파일 매직(`ARC\0`)으로** 아카이브를 찾아 2단계로
넘깁니다.

---

## ⭐ 가장 쉬운 길: QuickBMS 없이 (네이티브 · 파이썬)

맥에서 QuickBMS를 컴파일하는 게 번거롭다면, **컴파일이 아예 필요 없는**
순수 파이썬 추출기를 쓰세요. SIFAC의 두 포맷(`.cmp` LZMA, `ARC` 아카이브)을
QuickBMS와 동일하게 처리하도록 `LoveLive_*.bms` 스크립트와 QuickBMS 소스를
기준으로 구현했고, 왕복(round-trip) 테스트로 검증했습니다.

- **GUI:** 옵션의 **`QuickBMS 없이 추출 (네이티브 · 파이썬)`** 체크박스를 켜세요.
  QuickBMS가 안 잡히면 자동으로 켜집니다.
- **CLI:** `--native` 플래그.
  ```bash
  python3 sifac_extract.py /게임데이터 /출력 -j 8 --native --preset models
  ```

> 표준 라이브러리만 사용(`lzma` 포함)하므로 추가 설치가 없습니다. 매우 큰
> 아카이브는 통째로 메모리에 올리므로, 그런 경우엔 스트리밍 처리하는
> QuickBMS 쪽이 더 안전합니다. 실제 SIFAC 파일에서 문제가 보이면 샘플을
> 알려주시면 맞춰 드립니다.

## "QuickBMS 소스 경로"가 뭔가요? (What is the QuickBMS source path?)

= QuickBMS **저장소를 받아둔 폴더**입니다. 그 안에 `src/quickbms.c` 와
`Makefile` 이 들어 있습니다.

맥에는 Windows의 `quickbms.exe` 같은 **바로 쓰는 실행 파일이 없기 때문에**,
이 소스를 한 번 컴파일해서 `quickbms` 실행 파일을 만들어야 합니다. 이
도구가 그 컴파일과 설치를 대신 해줍니다(결과물은 `tools/bin/` 에 들어가
자동 인식). 즉, "소스 경로"는 **이미 받아둔 quickbms 저장소 폴더**를
가리키며, 그게 `noesis-llsifac` 옆(형제 폴더)에 있으면 **경로를 입력할
필요도 없습니다.**

## 빠른 시작 — 맥북 (Quick start on macOS) · 터미널 없이

1. **Python 준비** — Tk가 포함된 Python 3.
   - 권장: <https://www.python.org> 의 macOS 설치본 (Tk 포함), 또는
   - Homebrew: `brew install python python-tk`
2. **GUI 실행** — Finder에서 `run_mac.command` **더블클릭**.
   - 처음엔 macOS가 막을 수 있습니다 → 우클릭 → **열기**.
3. **QuickBMS 준비** — GUI 안에서 버튼으로 끝냅니다. (quickbms 줄이
   `NOT FOUND` 일 때만)
   - **[QuickBMS 빌드 (폴더 선택)…]** → 받아둔 QuickBMS 폴더를 고르면 자동 빌드, 또는
   - **[자동 다운로드+빌드]** → 인터넷에서 받아 빌드(네트워크 필요)
   - 끝나면 quickbms 경로가 **자동으로 채워집니다**.
   - QuickBMS 폴더가 형제 위치에 있으면 이 단계도 생략(자동 인식).
4. **추출** — 입력 폴더(게임 데이터)·출력 폴더를 고르고 ▶ **추출 시작**.

> 터미널을 선호하면 동일하게 빌드할 수 있습니다:
> ```bash
> cd noesis-llsifac/tools
> ./build_quickbms_macos.sh                 # 형제 폴더 자동 탐색
> ./build_quickbms_macos.sh /받아둔/quickbms # 저장소 폴더 직접 지정
> ./build_quickbms_macos.sh --download       # 자동 다운로드 후 빌드
> ```
> 맥에서 32비트(`-m32`) 빌드는 더 이상 동작하지 않으므로, 스크립트가
> 자동으로 64비트(SSL 비활성) 빌드로 재시도합니다. SSL은 QuickBMS의 자동
> 업데이트에만 쓰이고 추출에는 영향이 없습니다.

---

## GUI 사용법

| 항목 | 설명 |
|------|------|
| 입력 폴더 (Input) | 추출할 SIFAC 파일들이 있는 폴더 (하위 폴더 포함 재귀 스캔) |
| 출력 폴더 (Output) | 결과가 저장될 폴더 |
| quickbms 경로 | 자동 감지됨. 없으면 빌드하거나 **찾기…** 로 직접 지정 |
| 동시 작업 수 | 병렬 실행 개수. CPU 코어 수 정도가 적당 (속도 핵심) |
| 추출 대상 | 전체 / 모델링 / 라이브·모션 / 텍스처 |
| .cmp 압축해제 / .arc 추출 | 단계 on/off |
| 기존 파일 건너뛰기 | 이미 있는 파일은 덮어쓰지 않음 |

진행률 막대와 로그 창에서 실시간 상태를 볼 수 있고, **중지** 버튼으로
실행 중인 QuickBMS 프로세스를 즉시 종료할 수 있습니다.

---

## 명령줄 (CLI) — 자동화/대량 처리

GUI 없이도 동일한 엔진을 씁니다:

```bash
# 폴더 전체를 8개 동시 작업으로 추출
python3 sifac_extract.py /게임데이터 /출력 -j 8

# 모델링만
python3 sifac_extract.py IN OUT --preset models

# 라이브/모션만, 특정 파일만 (파일명 글롭)
python3 sifac_extract.py IN OUT --preset live --include "*live*"

# 압축해제만 / 아카이브 추출만
python3 sifac_extract.py IN OUT --stage cmp
python3 sifac_extract.py IN OUT --stage arc

# 무엇이 감지됐는지만 확인
python3 sifac_extract.py --check

# 실제 실행 없이 명령만 미리보기
python3 sifac_extract.py IN OUT --dry-run
```

주요 옵션:

| 옵션 | 의미 |
|------|------|
| `-j, --jobs N` | 동시 실행 개수 (기본: CPU 코어 수) |
| `--stage all\|cmp\|arc` | 전체 / 압축해제만 / 추출만 |
| `--preset all\|models\|live\|textures` | 아카이브 내부 콘텐츠 필터 프리셋 |
| `-f, --content-filter` | QuickBMS `-f` 필터를 직접 지정 (프리셋보다 우선) |
| `--include / --exclude GLOB` | 입력 파일명 글롭으로 포함/제외 (반복 가능) |
| `--skip-existing` | 덮어쓰지 않고 건너뜀 (`-k`) |
| `--quickbms PATH` / `--scripts DIR` | 경로 수동 지정 |
| `-v, --verbose` | QuickBMS 출력까지 자세히 |

### 출력 구조

```
출력/
├─ 01_decompressed/…   # .cmp 압축해제 결과 (입력 폴더 구조를 그대로 미러링)
└─ 02_extracted/<경로>/<아카이브이름>/…   # ARC 에서 풀린 .bmarc / .btx / …
```

아카이브당 폴더는 **딱 한 단계**만 만듭니다. 그리고 폴더 이름이 연속으로
겹치면(예: `live_0001/live_0001`) 자동으로 **하나로 합쳐서** 깊은 중복
폴더가 생기지 않습니다.

- GUI: **`중복 폴더 이름 합치기`** 체크박스 (기본 켜짐)
- CLI: 기본 켜짐. 끄려면 `--no-collapse`

> input → output1 → output2 처럼 **여러 번 추출**할 때 같은 이름의 폴더가
> 계속 겹쳐 깊어지던 문제가 이 기능으로 해결됩니다.

## 추출한 라이브 타임라인 확인

`btl_parse.py`는 추출한 `scene_chara` 또는 `scene_stage` BTLB 파일의 트랙,
이벤트 시작 프레임·길이와 원본 페이로드를 보여줍니다. `--json`을 붙이면
트랙의 시작·종료 참조를 포함한 전체 결과를 표준 출력으로 받습니다.
캐릭터 type 10의 `weight_percent`는 원본 +4 바이트를 표시하는 기존 필드명입니다.
이 바이트의 동작은 원본 페이로드와 함께 해석해야 합니다.
캐릭터 type 17·21·22의 `face_command` 값은 eboot가 읽는 이름을 씁니다.
type 17의 `playbackRate`는 고정 표정 레이어 1400(눈물 루프)을 켜고 끌 때의
재생 속도입니다. type 21의 1번 바이트와 type 22의 두 번째 워드(하위 바이트)인
`speed`는 시선 속도 코드로, 101은 1.0, 99는 0.08, 그 밖의 값은 0.34를
갱신마다 적용합니다. 이전 이름 `tearyStrength`, `eyeFacialId`는 출력하지 않습니다.

```bash
python3 btl_parse.py ./scene_chara_0540_00.btlb --limit 10
python3 btl_parse.py ./scene_stage_0540_00.btlb --json > stage.json
```

---

## 추출 후: ⭐ FBX로 바로 변환 (Noesis 불필요, MMD 아님)

풀린 `.bmarc`(모델/모션), `.bscam`(카메라), `.btx`(텍스처)를 **Noesis 없이**
곧바로 **FBX + PNG** 로 변환합니다. Noesis로 하나씩 여는 것보다 훨씬 빠르고,
`noesis-vmd`(MMD용 PMX/VMD)와 달리 **Blender·Unity·Unreal·Maya** 등에서
바로 쓰는 표준 FBX를 만듭니다.

```bash
# GUI: ② 변환 → FBX 탭 (run_mac.command / sifac_gui.py)
# CLI: 폴더 전체를 8개 동시 작업으로 FBX/PNG 변환
python3 sifac_convert.py /추출결과 /fbx출력 -j 8

# 모델/무대만 · 모션만 · 카메라만 · 텍스처만
python3 sifac_convert.py IN OUT --preset models
python3 sifac_convert.py IN OUT --preset animations
python3 sifac_convert.py IN OUT --preset cameras
python3 sifac_convert.py IN OUT --preset textures

# 무엇이 변환될지 미리 보기
python3 sifac_convert.py IN OUT --check
```

| 입력 | 출력 |
|------|------|
| 모델/무대 `.bmarc` | `.fbx` — 뼈대(스켈레톤)·스키닝·머티리얼·모프(표정) |
| 모션 `mot_*.bmarc` | `.fbx` — 같은 폴더의 모델을 리깅 + 모션을 take로 |
| 카메라 `.bscam` | `.fbx` — 위치·회전·FOV 애니메이션 카메라 |
| 텍스처 `.btx`/`texture.pac` | `.png` |

주요 옵션:

| 옵션 | 의미 |
|------|------|
| `-j, --jobs N` | 동시 실행 개수 (기본: CPU 코어 수) |
| `--preset all\|models\|animations\|cameras\|textures` | 변환 대상 |
| `--engine auto\|blender\|python` | FBX 생성 엔진 (아래 설명) |
| `--up-axis y\|z` | 출력 FBX의 Up 축. `y`(기본)는 **SIFAS·Maya·Unity와 동일한 Y-up** — 기존 SIFAS 모딩 툴 FBX와 같은 방향. `z`는 Z-up 파일. 둘 다 Blender에선 똑바로 섭니다 |
| `--scale F` | 전체 지오메트리/애니메이션 스케일 (기본 1.0) |
| `--anim-only` | 모션은 뼈+애니만 (메시 제외, 파일 작게) |
| `--bundle-motions` | 한 폴더의 모션들을 모델 FBX 하나에 take로 묶기 |
| `--models-dir DIR` | 모델이 모여있는 폴더. 라이브/모션이 모델과 다른 폴더에 있을 때, 캐릭터 이름(예: `03_kotori`)으로 자동 매칭 |
| `--model PATH` | 모든 모션을 리깅할 모델을 강제 지정 |
| `--no-morphs` / `--no-textures` | 모프 / 텍스처 디코드 생략 |
| `--include / --exclude GLOB` | 파일명 글롭으로 포함/제외 |
| `--skip-existing` | 이미 있는 결과는 건너뜀 |

> **⭐ FBX 엔진 (`--engine`):** 두 가지 엔진을 제공합니다. **둘 다 Blender에서
> 메시·스키닝·애니가 정상**으로 들어옵니다(아래 “Blender 호환” 참고).
>
> - **`python`**(권장·기본 후보) — 순수 파이썬 라이터. **무설치·빠르고**, Blender·
>   Unity·Maya 모두에서 바르게 deform/애니됩니다. 바인드 행렬·`BindPose`·단위(미터)를
>   표준대로 써서, 캐릭터가 **약 1.5 m로 똑바로(머리 위)** 들어옵니다.
> - **`blender`** — Blender 파이썬 모듈 `bpy`로 리그를 만들어 Blender가 직접 FBX를
>   내보냅니다. Blender의 본 방향(head/tail/roll)을 그대로 따르므로, Blender에서
>   **본 축까지 네이티브**로 맞추고 싶을 때 좋습니다. `pip install bpy` 필요(파이썬
>   버전 일치), 파일당 수십 초로 느립니다.
> - **`auto`**(기본) — `bpy`가 깔려 있으면 `blender`, 없으면 `python`.
>
> 대부분은 **무설치·고속의 `python`** 으로 충분합니다. Blender의 본 방향 컨벤션까지
> 완전히 맞춰야 하면 `pip install bpy` 후 `--engine blender`.
>
> > **방향(Up 축):** 두 엔진 모두 **기본 `--up-axis y`(Y-up)** 로, 기존 **SIFAS
> > 모딩 툴 FBX와 같은 축**으로 나옵니다 — Blender에선 똑바로 서고, Maya/Unity에서도
> > SIFAS와 동일하게 정렬됩니다. Blender 기본 Z-up 파일이 필요하면 `--up-axis z`.
> > (이전엔 `blender` 엔진이 옆으로 누워 SIFAS와 어긋났는데, 이제 바로잡혔습니다.)

> **모션 → 모델 짝짓기:** 모션 파일에는 본 이름만 있어 모델의 rest pose가
> 필요합니다. ① 같은 폴더의 모델 → ② 입력 트리 전체의 모델 → ③ `--models-dir`
> 폴더 순으로, **캐릭터 이름(`mot_03_kotori_…` ↔ `mod_03_kotori_…`)으로 자동
> 매칭**합니다. SIFAC처럼 `live/`(모션)와 모델이 분리돼 있으면 `--models-dir`로
> 모델 폴더를 가리키세요. 강제 지정은 `--model`.
>
> ```bash
> # 라이브(모션) 폴더를 변환하면서, 모델은 따로 추출해둔 폴더에서 매칭
> python3 sifac_convert.py /추출/live /fbx --preset animations --models-dir /추출/models
> ```

> **좌표계/UV:** Y-up이며 V축을 게임(좌상단)→FBX(좌하단)에 맞춰 뒤집습니다.
> 방향/스케일은 임포터에서도 조정할 수 있습니다.

### 카메라를 JSON 트랙으로 내보내기

`sifac_camera.py`는 `.bscam` 또는 이 도구가 만든 바이너리 카메라 FBX에서 위치,
회전 쿼터니언과 FOV를 읽어 Y-up JSON 트랙을 만듭니다. 카메라 FBX는 take의 시간
구간을 유지합니다. `--fps`를 카메라 FBX에 지정하면 같은 재생 시간에 맞춰 샘플링하고,
키 사이 회전은 Y-up으로 변환한 쿼터니언을 보간합니다. `.bscam`에 `--fps`를
지정하면 원본 프레임 수를 유지한 채 프레임 간 시간을 바꿉니다.

`.bscam`을 FBX로 내보낼 때 위치·회전·FOV의 컷 표시를 채널별로 옮깁니다.
컷 표시 없이 만들어진 이전 FBX의 컷을 복원하려면 원본 `.bscam`에서 다시 내보냅니다.
툴킷의 FBX → JSON 변환에서 컷이 적용됩니다. Blender 4.3의 기본 FBX 임포터는
애니메이션 키를 선형 보간으로 가져옵니다.

```bash
python3 sifac_camera.py --in ./camera_0540.bscam --out ./camera.json
python3 sifac_camera.py --in ./camera_0540.fbx --out ./camera.json --fps 30
```

> **BC7/BC6H 텍스처:** 표준 라이브러리만으로 raw·BC1~BC5를 디코드합니다.
> 고급 BC7/BC6H는 `pip install texture2ddecoder` 가 있으면 디코드하고, 없으면
> 해당 텍스처만 건너뜁니다(지오메트리/머티리얼은 정상 출력).

> **검증:** FBX 인코더·씬 빌더·텍스처 파이프라인은 자체 테스트로 검증합니다
> (`python3 tools/tests/test_convert.py`). 파일별 오류는 비치명적이라 나머지
> 변환은 계속됩니다. 실제 게임 파일에서 이상이 보이면 샘플을 알려주세요.

## ⭐ SIFAC 모션 → SIFAS 애니메이션 (Unity 없이 직접 리타깃)

SIFAC(PS4/아케이드) 모션 BMARC 또는 FBX를 SIFAS용 `.anim` 클립으로 변환합니다.
두 모델의 원본 기준 자세에서 관절 축을 맞춘 뒤 매 프레임의 골반, 팔다리, 손바닥과
손가락 방향을 SIFAS의 뼈 길이에 맞춰 재구성합니다.

원본 BMA 키를 직접 읽는 BMARC 경로에서는 원본 모델의 BML 뼈대를 함께 엽니다.
FBX 경로에서는 Blender로 재생 자세를 읽습니다. 스킨이 없는 모션 전용 FBX의
기준 자세는 첫 프레임에서 유도될 수 있으므로, 같은 캐릭터의 원본 기준 자세 FBX를 지정하세요.

```bash
# Blender 파이썬 모듈이 필요합니다. pip install bpy

# 원본 BMA 모션과 모델 BML로 변환
python3 sifac_anim_retarget.py \
    --sifac mot_06_maki_0510.bmarc --source-rest mod_06_maki.bmarc \
    --out 0510.anim --name "0510 Daring"

# 모션 전용 FBX와 동일한 원본 기준 자세 FBX 사용
python3 sifac_anim_retarget.py \
    --sifac mot_06_maki_0510.fbx --source-rest mod_06_maki.fbx --out 0510.anim

# 같은 캐릭터의 BMARC 모션 폴더 일괄 변환
python3 sifac_anim_retarget.py --batch ./sifac_motions \
    --source-rest mod_06_maki.bmarc --outdir ./anim_out
```

> **경로(중요):** 실제 SIFAS 게임 `.anim`은 본 경로를 **멤버 오브젝트 기준
> 상대경로**(`Reference/Move/Hips_Position/Hips/...`)로 바인딩합니다(애니메이터가
> 멤버에 붙어 있음). 그래서 **기본값은 접두어 없음**입니다. 멤버 이름을
> 앞에 붙이면(`ch0004_co0019_member/...`) 모델의 트랜스폼과 경로가 안 맞아
> **아무 반응이 없습니다**. 애니메이터가 멤버보다 위에 있는 특수한 셋업일
> 때만 `--member ch0004_co0019_member`로 접두어를 켜세요.

| 옵션 | 의미 |
|------|------|
| `--sifac MOTION` / `--out ANIM` | 입력 SIFAC 모션 BMARC 또는 FBX와 출력 `.anim` |
| `--source-rest MODEL` | 모션과 같은 형식의 원본 SIFAC 기준 모델 |
| `--take NAME` | 여러 애니메이션이 든 BMARC에서 읽을 모션 이름 |
| `--batch DIR` / `--outdir DIR` | 기준 모델과 같은 확장자의 모션을 일괄 변환. 기준 모델 생략 시 FBX |
| `--member 이름` | (선택) 경로 접두어. 기본은 **없음**(게임 클립과 동일한 멤버 상대경로). 애니메이터가 멤버 위에 있을 때만 지정 |
| `--name 이름` | 클립 이름 (기본: 파일명) |
| `--prefab P` | 번들 스켈레톤 대신 특정 SIFAS 멤버 `.prefab`을 사용 |
| `--start N` / `--end N` | 변환할 프레임 구간 (원본 프레임) |
| `--step K` | 프레임 데시메이션 (예: `2` = 절반 키) |
| `--song-length SEC` | SIFAS 노래 길이(초). 모션이 더 길면 지정한 길이에 들어가는 프레임만 남깁니다 |
| `--trim-mode front\|both\|back` | `front`는 앞을 잘라 끝을 맞춥니다(기본값). `both`는 양쪽을 잘라 가운데를 유지하고, `back`은 뒤를 잘라 시작을 맞춥니다 |
| `--no-root-motion` | 무대 이동·상하 바운스(루트 모션) 생략 |
| `--no-twist-bones` | 롤/트위스트 본(`*ArmRoll`/`*ForeArmRoll`) 구동 생략 (아래 참고) |
| `--twist-strength X` | ArmRoll/ForeArmRoll을 **얼마나** 적용할지. `1.0`=게임값(기본), `0`=끔, `>1`=더 강하게 |
| `--smooth N` | (선택) N프레임 저역통과로 빠른 움직임(주로 팔)을 부드럽게. 기본 `0`(충실). `3`~`5` 권장 |
| `--format LIST` | 출력 형식(쉼표): `anim,fbx,glb,gltf,bvh` 중 선택. 기본 `anim`. 예: `--format anim,fbx,glb` |
| `--target-model FBX` | **fbx/glb/bvh 전용.** 내 SIFAS 캐릭터 FBX(메시+아마튜어)에 모션을 **절대 월드 방향**으로 직접 구워 넣습니다. 내 모델에서 바로 맞게 재생됩니다. (`.anim`엔 영향 없음) |

> **GUI:** 도구상자(`sifac_gui.py`)의 **③ 리타깃 → SIFAS** 탭에서 위 옵션을
> 슬라이더·체크박스로 그대로 조절할 수 있습니다(ArmRoll 강도, 부드러움, 프레임
> 간격, **노래 길이와 자를 위치**, 모델에 굽기, 형식 선택, 일괄 폴더 처리). `bpy`는 ② 변환
> 탭의 원클릭 설치를 그대로 씁니다.

#### 노래 길이에 맞춰 자르기

모션이 노래보다 길면 `--trim-mode`로 유지할 구간을 고릅니다. 첫 유지 프레임부터
시간을 0으로 시작하고 루트 이동의 기준도 그 프레임으로 옮깁니다. 모션이 노래
길이 안에 들어오면 전체 구간을 유지합니다. 모션 재생 속도는 원본을 따릅니다.

```bash
# 더 긴 클립의 시작 구간을 유지하고 뒷부분을 잘라냄
python3 sifac_anim_retarget.py --sifac mot_06_maki_0510.fbx \
    --out 0510.anim --song-length 90.5 --trim-mode back
```

#### 여러 형식으로 내보내기 (`--format`)

`.anim`은 Unity 에디터에 바로 드롭하는 형식이고, **FBX / glTF(.glb) / BVH**는
SIFAS 리그에 모션을 **구워서**(bake) 내보내므로 Blender·Maya·웹 등 어떤 DCC에서나
열립니다. 한 번에 여러 개도 가능합니다:

```bash
python3 sifac_anim_retarget.py --sifac mot_06_maki_0510.fbx \
    --out 0510.anim --twist-strength 0.8 --smooth 3 \
    --format anim,fbx,glb,bvh
```

- **anim** — Unity 제네릭 AnimationClip(에디터 텍스트). Unity 프로젝트에 바로.
- **fbx** — 뼈대+애니. 표준. 어떤 툴에서나.
- **glb / gltf** — 범용·웹 3D 표준(`glb`=단일 바이너리).
- **bvh** — 모캡 텍스트. ⚠️ BVH는 본 **롤(축 비틀림)** 을 담지 못해(관절 오프셋만 저장)
  이 리그의 방향을 정확히 표현할 수 없습니다(왕복 오차 수십 도, 일부 툴은 임포트
  거부). 가능하면 **fbx/glb를 쓰세요.**

> ### ⭐ 내 모델에 바로 입히기 — `--target-model`
>
> FBX/glTF 클립은 회전을 각 **본의 로컬 축** 기준으로 저장합니다. 그런데 우리가
> 재구성한 코어 스켈레톤과 실제 SIFAS 모델은 같은 관절을 같은 위치에 두더라도 본의
> **롤(로컬 축 비틀림)** 이 다릅니다. 그래서 이름만 맞춰 로컬 회전을 그대로 복사하면
> 팔다리가 뒤틀립니다(측정 ~63°). `--target-model`을 주면 **내 캐릭터 FBX에 모션을
> 절대 월드 방향으로 직접 구워** 각 본의 로컬 값은 Blender가 풀어내므로, 모델의 본 롤과
> **무관하게**(측정 ~0°) 내 모델에서 그대로 맞게 재생됩니다. 메시까지 함께 내보내므로
> 결과 FBX/glb는 **움직이는 내 캐릭터** 자체입니다.
>
> ```bash
> python3 sifac_anim_retarget.py --sifac mot_06_maki_0510.fbx \
>     --out 0510.anim --format fbx,glb \
>     --target-model ch0004_co0019.fbx          # ← 내 SIFAS 모델
> ```
>
> `--target-model` 없이 fbx/glb를 뽑으면 **재구성 코어 스켈레톤**만 나옵니다 —
> 그 자체로는 충실하지만, 본 축이 다른 리그에 입히면 뒤틀립니다. (Unity는 `.anim`을
> 그대로 쓰면 되므로 이 과정이 필요 없습니다.)

> 루트/무대 이동은 FBX·glTF에서는 오브젝트(아마튜어) 트랜스폼 애니로, BVH에서는
> 루트 본 채널로 함께 구워집니다. `--no-root-motion`으로 끌 수 있습니다.

**무엇이 들어가나:** 두 리그가 공유하는 **코어 본 60개의 회전 곡선** +
**`Hips_Position` 위치 곡선**(루트/무대 모션 — 실제 게임 클립과 같은 노드) +
**롤/트위스트 본 4개**(아래 “트위스트 본” 참고).
출력은 표준 제네릭 `.anim`(쿼터니언 `m_RotationCurves`, CRC32 경로 해시의
`ClipBindingConstant`, 60fps 메타)이라 Unity에 그대로 드롭하면 됩니다. 경로·
바인딩·해시·세트팅 구조를 실제 SIFAS `.anim`과 맞춰 검증했습니다(`attribute`
1=위치/2=회전, `typeID 4`=Transform). 그 외 SIFAS에만 있는 본(`Spine2` 등)은
부모를 따라가되 부모 기준 rest를 유지합니다. `m_EulerCurves`/`m_EditorCurves`는
에디터 표시용이라 비워두며 런타임 재생에는 영향이 없습니다.

#### 트위스트 본 — 어깨·팔 살 접힘(파임) 방지

SIFAS 리그에는 SIFAC에 없는 **롤 본**(`Left/RightArmRoll`,
`Left/RightForeArmRoll`)이 있습니다. 이 본들을 rest로 두면 팔/손목이 크게
비틀릴 때 어깨·팔꿈치 살이 **사탕 포장지처럼 접히고 안쪽으로 파입니다**. 실제
SIFAS 게임 클립은 이 본들을 구동해 비틀림을 분산시킵니다. 이 도구는 그 게임
리그 공식을 **그대로** 재현합니다 — 출하된 클립(`ch0202`)에서 측정한 값:
`ArmRoll = −½·(Arm의 X축 비틀림)`, `ForeArmRoll = +½·(Hand의 X축 비틀림)`(교과서
적 절반 비틀림). 측정 결과 상완 어깨쪽 단면이 강한 비틀림 프레임에서 약 **20%
더 채워져**(덜 파임) 보입니다. 끄려면 `--no-twist-bones`.

> **부드러움(smoothness)에 대해:** 직접 리타깃은 **원본의 빠른 팔 동작을 그대로**
> 살립니다. Humanoid 리타깃 결과보다 “덜 부드럽게” 느껴질 수 있는데, 이는
> Humanoid가 머슬 공간으로 **빠른 팔 움직임을 클램프·평활화(손실)** 하기 때문이고,
> 우리 결과의 그 동작은 **지터(노이즈)가 아니라 실제 모션**입니다(스파이크의
> 99%가 여러 프레임에 걸친 지속 동작). 더 부드러운(Humanoid 같은) 느낌을 원하면
> `--smooth 3` 정도로 살짝 저역통과를 거세요 — 충실도를 조금 내주고 팔을 부드럽게
> 만듭니다.

> **검증:** 좌표 변환은 라운드트립으로 검증됩니다 — 리그를 다시 만들어 되읽으면
> 프리팹 자신의 로컬 쿼터니언을 **~0.04°** 이내로 복원하고, 추출한 로컬 회전을
> Unity 계층으로 다시 누적하면 의도한 월드 포즈를 **~0.1°** 이내로 재현합니다.
> 좌우 본도 정확히 일치합니다(미러 없음). `--member`에 들어가는 대상 캐릭터의
> 멤버 오브젝트 이름만 맞추면 됩니다. 코어 스켈레톤은 모든 SIFAS 아이돌이
> 공유하므로 번들 스켈레톤으로 충분하고, 특정 코스튬에 정확히 맞추려면
> `--prefab`로 그 캐릭터의 멤버 프리팹을 가리키세요.

**Direct retargeting** reads an original motion BMARC and its original model BMARC,
or an FBX and its matching source bind. It matches authored joint directions to
the target skeleton and writes member-relative Unity Generic animation curves.

### 팔만 자연스럽게: 충실한 본체 + Humanoid 팔 병합 (`sifac_anim_merge.py`)

직접 리타깃은 **원본 SIFAC 모션에 충실**합니다 — 몸통·다리·손가락·루트 모션엔
이상적입니다. 그런데 **팔**은 SIFAC가 가리키는 그대로 SIFAS 리그에 올리면
어색해 보일 수 있습니다. SIFAS 캐릭터는 자기 리그의 자연스러운 가동범위로 팔을
들어야 자연스러운데, 그게 바로 Unity Humanoid 리타깃이 만들어주는 결과입니다.

이 도구는 **둘의 장점만** 합칩니다: 충실한 클립에서 **팔 그룹만** Humanoid
클립의 곡선으로 바꾸고, 나머지(몸통·다리·**손가락**·루트)는 전부 충실한 쪽을
유지합니다.

```bash
# 1) 충실한 .anim (sifac_anim_retarget.py 결과)
# 2) 자연스러운 .anim (같은 모션을 Unity Humanoid로 리타깃한 것)
# 3) 병합  →  자연스러운 팔 + 충실한 손가락/몸/다리
python3 sifac_anim_merge.py faithful.anim natural.anim out.anim
```

- 두 클립은 **같은 모션, 같은 SIFAS 스켈레톤(멤버 상대경로), 시간 정렬**이어야 합니다.
- 기본으로 Humanoid에서 가져오는 본: `LeftShoulder RightShoulder Left/RightArm
  Left/RightForeArm Left/RightHand Neck Head` (+`*Roll`). `--natural-bones` /
  `--also-natural`로 조절. 나머지·**손가락은 충실한 쪽** 유지(Humanoid가 손가락을
  뭉개는 걸 보완).
- **48° 방향 차이는 문제 없음**: 로컬 회전은 전역 회전에 불변이라, 바꿔 끼운
  팔이 자동으로 본체의 방향 프레임을 따릅니다.

> **English:** `sifac_anim_merge.py` combines a *faithful* clip (the direct
> retarget) with a *natural* clip (your Unity Humanoid retarget): it keeps every
> curve from the faithful one except the **arm group**, which it swaps in from
> the Humanoid clip. Result = Humanoid-natural arms that fit the SIFAS rig +
> faithful body, legs, **fingers** and root motion. The two clips must be the
> same motion on the same SIFAS skeleton, time-aligned. Local rotations are
> global-rotation-invariant, so the swapped arms inherit the body's facing
> automatically.

### Unity 번들로 주입 (`sifac_anim_to_bundle.py`)

리타깃 결과를 UnityPy로 바로 번들에 넣을 수도 있습니다. `--bundle-template`을
지정하면 요청한 출력 형식에 번들을 추가합니다. `--format unity`를 함께 쓰면
리타깃 샘플에서 번들만 바로 생성합니다.

```bash
python3 sifac_anim_retarget.py \
    --sifac mot_06_maki_0510.bmarc --source-rest mod_06_maki.bmarc \
    --bundle-template original.unity3d --bundle-target ch0202_so2003 \
    --format unity --out 0510.unity3d

python3 sifac_anim_retarget.py --batch ./sifac_motions \
    --source-rest mod_06_maki.bmarc --bundle-template original.unity3d \
    --format unity --outdir ./bundle_out
```

일괄 변환은 원본 폴더 구조를 유지하고 각 모션의 파일명으로 `.bundle`을 씁니다.
각 출력은 같은 템플릿의 복사본이며 기존 클립 이름과 번들 구조를 유지합니다.
전체 곡 설치용 `.sifasmv`를 만들려면 곡과 무대, 타임라인을 별도로 구성해야 합니다.

캐릭터가 섞인 BMARC 폴더는 `--models-dir`로 원본 모델 폴더를 지정합니다.
먼저 아래 명령으로 변환 계획을 확인하고, 준비된 파일을 변환하려면 `--plan-only`를 뺍니다.

```bash
python3 sifac_anim_retarget.py --batch ./sifac_motions --models-dir ./sifac_models \
    --profiles ./cast.json --song-clocks ./clocks.json \
    --format unity --outdir ./bundle_out --plan-only
```

예를 들어 `cast.json`은 캐릭터별 SIFAS 프리팹과 출력 번들 템플릿을 지정할 수 있습니다.
프로필의 경로는 JSON 파일 위치를 기준으로 해석합니다. 같은 설정을 공유하면 CLI 옵션을 쓸 수 있습니다.

```json
{
  "01_honoka": {"prefab": "targets/honoka.prefab", "bundle_template": "templates/honoka.bundle", "bundle_target": "honoka_stock"},
  "09_nico": {"skeleton": "targets/nico.json", "bundle_template": "templates/nico.bundle", "bundle_target": "nico_stock"}
}
```

`mot_01_honoka_…`의 원본 모델은 `mod_01_honoka.bmarc`로 찾고, 모션 내부의 테이크와 본 이름도 확인합니다.
같은 이름의 원본 후보 내용이 서로 다르거나 `mod_01_honoka_…`처럼 접미사가 붙은 모델을 사용하려면 프로필에 `source_rest`를 명시하세요.
테이크가 여러 개면 `--take`로 고를 수 있습니다. 충돌이나 입력 문제가 있는 항목은 계획에 이유가 표시되고,
다른 항목은 계속 처리합니다. `--plan-only`는 출력 파일이나 폴더를 생성하지 않습니다.

`--song-clocks`는 곡 번호별로 원본 시작과 끝 프레임을 선택합니다. 예를 들어
`{"0550":{"start":600,"end":7526}}`를 지정합니다. 해당 곡의 범위가 빠졌거나
테이크가 범위를 포함하지 않으면 계획에서 검토 대상으로 표시합니다.

`.anim`은 Unity **에디터** 텍스트 자산입니다. 게임은 **AssetBundle**(바이너리
`UnityFS`)을 읽으므로, 클립을 게임에 넣으려면 번들 안에 들어가야 합니다. Unity
없이 번들을 **처음부터** 만드는 건 불안정하므로, 이 도구는 게임에서 추출한 **실제
번들을 템플릿**으로 받아 그 안의 `AnimationClip`을 우리 클립으로 **바꿔치기**한 뒤
다시 묶습니다 (`pip install UnityPy numpy`, Unity·bpy 불필요).

번들에 쓰기 전에 노드 스케일 검사(`nodescale_safe.py`)를 통과해야 합니다. 실패하면 번들을 쓰지 않고
멈춥니다. 수평 이동은 `Reference/Move`에, 골반 높이만 `Hips_Position`에 있어야 합니다
(`Hips_Position` X/Z는 리그 기본값으로 고정). 순정 SIFAS 동작과 같은 형태입니다. 이렇게 해야 의상의
`LiveCoreMemberNodeScaling`(Move·엉덩이·머리·가슴 크기)이 어느 캐릭터나 의상에서도 그대로 적용됩니다.
`sifac_anim_retarget.py`는 기본으로 이 형태를 씁니다. `--legacy-hips-position-travel`로 만든 클립은
이동 거리가 캐릭터마다 달라지므로 이 도구가 거부합니다. `sifac_port_timeline.py`는 MemberScale 트랙이
있으면 분리하고 같은 검사를 실행합니다.

루트 이동이 있는 클립은 원본 골반 위치와도 비교합니다. 번들에 쓴 `Move` + `Hips_Position`이 모든
프레임에서 리타깃한 원본 골반 위치와 1e-6m 안에서 같아야 합니다. 어느 캐릭터의 Move 값으로 이동을
나누면 일정한 비율이 생기므로 거부됩니다(`Move` 쪽으로 옮긴 나눗셈도 같습니다). `--format unity`는
리타깃 샘플을 바로 넘깁니다. `.anim`을 쓰면 옆에 `CLIP.source-root.json`이 함께 생기고, 아래 주입
명령이 이 파일을 읽습니다(다른 위치는 `--source-root`). 이 파일이 없는 루트 이동 클립은 쓰지 않습니다.

```bash
# 1) (선택) 번들 내부 형식 확인
python3 sifac_anim_to_bundle.py --inspect mvjubr_0.unity --dump-tree

# 2) 주입: 템플릿 번들 + 우리 .anim → 새 번들
python3 sifac_anim_to_bundle.py --template mvjubr_0.unity \
    --anim 0510.anim --out 0510_inj.unity
```

> **형식(확인됨):** SIFAS 번들은 **Unity 2018.4**, 클립은 **제네릭**이라 모션이
> `m_MuscleClip`(런타임)에 들어 있고 에디터 커브(`m_RotationCurves`)는 **비어
> 있습니다**. 바인딩(`genericBindings`)은 `path`가 멤버 상대경로의 **CRC32 해시**,
> `attribute` 1=위치·2=회전(쿼터니언)·3=스케일·4=오일러, `typeID` 4(Transform).
> 이 도구는 우리 클립을 **DenseClip**(모든 커브를 균일 샘플링) 하나로 베이크하고
> Streamed/Constant를 비워, 커브 인덱스 순서 = 바인딩 순서가 되게 합니다.
> **클립 이름은 기본적으로 유지**하므로(예: `ch0202_so2003`) 게임이 그 자리에서
> 우리 모션을 로드합니다. 나머지(Avatar·Animator·본 계층·다른 에셋)는 그대로.

> **검증:** 헤드리스로 — 써 넣은 DenseClip을 다시 디코드하면 원본 `.anim` 값과
> **~1e-7**까지 일치하고, 번들 repack→reload도 정상입니다. **게임 내 실제 재생만**
> Unity가 필요하니 마지막엔 게임에서 확인하세요. (이름을 바꾸려면 `--clip-name`,
> 샘플레이트는 `--fps`.)

> **English:** `.anim` is a Unity *editor* asset; the game loads binary
> AssetBundles. `sifac_anim_to_bundle.py` takes a **template bundle** (a real
> SIFAS animation bundle you extracted) and bakes the retargeted motion into its
> runtime clip, then repacks — Unity-free, via `UnityPy`. SIFAS clips
> (Unity 2018.4, generic) keep motion in `m_MuscleClip`, so the tool writes a
> single `DenseClip` with matching `genericBindings` (CRC32 path hash, attribute
> 1=pos/2=rot, typeID 4) and keeps the clip name so the game loads your motion in
> its place. The written clip decodes back to the source `.anim` to ~1e-7 and the
> bundle re-loads cleanly; only in-game playback needs Unity, so test it there.

### 순정 MV 곡쌍으로 립싱크 강도 보정

`sifac_lip_sync.py`는 같은 곡의 SIFAC 가사 BTLB와 순정 SIFAS Unity Timeline에서
같은 출연자의 음소 구간을 비교합니다. `--member-slots`에는 SIFAC 캐릭터 ID와
순정 SIFAS MV의 실제 출연 위치를 넣습니다. 두 가사 타임라인의 시작점 차이를
별도로 확인했다면 `--offset-frames`에 SIFAS에서 SIFAC을 뺀 차이를 60Hz 프레임
단위로 지정합니다. 이 값에는 각 게임의 음원 시작점과 가사 타임라인 사이의 차이도
반영해야 합니다.

이 옵션을 생략하면 음소 일치로 시작점 차이를 추정합니다. 첫 ±4.5초 탐색에서
충분한 일치를 찾지 못하면 ±15초로 넓힙니다. 넓은 탐색은 번갈아 배치한 두 구간
묶음에서 각각 뚜렷한 결과가 나오고 시작점 차이가 6프레임 이내로 맞을 때 사용합니다.
한 구간에 다른 시간 차이를 뒷받침하는 자료가 있으면 비교를 중단합니다.

개인 가사 트랙과 얼굴 트랙은 캐릭터 ID로 정해집니다. 게임의 트랙별 캐릭터 표(eboot
0x5e80d0)에 따라 μ's 캐릭터 1-9는 가사 트랙 2-10, Aqours 캐릭터 11-19는 가사 트랙
2-10, Saint Snow 캐릭터 21과 22는 가사 트랙 11과 12를 씁니다. 얼굴 트랙 번호는 가사
트랙 번호보다 1 작습니다. 예를 들어 캐릭터 11은 가사 트랙 2와 얼굴 트랙 1을 씁니다.
이 표에 없는 캐릭터 ID는 거부합니다. 다른 가사 트랙을 써야 할 때만
`compare --lyric-lanes`와 `export --lyric-lane`으로 트랙 번호를 직접 지정합니다.
비교에 지정한 개인 트랙이 원본에 없으면 해당 트랙 번호를 확인할 수 있도록 오류를
표시합니다.

비교 결과의 `member_coverage`에는 출연자별 원본 큐 수, 대응한 큐 수, 시간 차이를
고려해 가져올 수 있는 강도 수가 표시됩니다. 공통 트랙과 개인 트랙을 따로 집계합니다.
개인 트랙에서 선택한 다른 출연자가 같은 입 모양을 큐 길이의 절반 이상 함께 쓰면
동시 발음으로 집계합니다. 같은 곡에서도 두 게임의 개인 파트 배정은 다를 수 있습니다.

```bash
python3 tools/sifac_lip_sync.py compare --modtools "$modtools" \
  --lyrics "$source_lyrics" --stock-timeline "$stock_timeline" \
  --song-id 0120 --member-slots 1:1,4:2,3:3,6:4,2:5,8:6,9:7,5:8,7:9 \
  --output 0120-pairs.json

python3 tools/sifac_lip_sync.py calibrate \
  --pair 0120-pairs.json --pair 0020-pairs.json --output lip-profile.json

python3 tools/sifac_lip_sync.py export --modtools "$modtools" \
  --lyrics "$target_lyrics" --performer-id "$member" \
  --audio-lead-ms "$score_lead" --duration "$audio_seconds" \
  --profile lip-profile.json --output lip-plan.json
```

곡을 하나씩 제외해 봐도 예측이 개선되는 조건만 보정 규칙에 남깁니다. 원본 입 모양 번호를
기준으로 학습하므로 `I`와 작은 `I`를 구분할 수 있습니다. 근거가 부족한 조건에서는
기존 강도 1을 사용합니다. 같은 곡과 같은 출연자의 순정 비교 결과가 있으면
`export --reference 0120-pairs.json`으로 매칭된 음소의 개별 강도를 가져올 수 있습니다.
넓은 탐색으로 만든 비교에서는 두 구간 묶음의 추정치 주변에서 같은 강도가 유지되는
음소만 가져옵니다. 나머지 음소는 기본 강도나 지정한 작은 `I` 보정을 사용합니다.
`--stock-fades`를 함께 지정하면 각 음소의 양쪽에 최대 0.10초의 완만한 전환을 넣습니다.
짧은 음소의 각 전환은 해당 구간 길이의 절반으로 제한합니다.

같은 연속 모프 얼굴을 사용하는 순정 참조에서 반복 음소 경계를 옮기려면 비교와
`export --reference`에 각각 `--repeat-joins`를 추가합니다. 원본과 순정에서 같은
모음의 두 큐가 정확히 맞닿고, 정렬된 경계 차이가 60Hz 한 프레임 이내이며, 순정
경계 양쪽이 최대값의 절반 이상을 유지하는 경우 해당 끝점 두 값만 가져옵니다.
이미 지정된 출연자 슬롯, 원본 큐의 시간, 개별 최대 강도 및 바깥쪽 전환은 함께 보존됩니다.

순정 MV 없이 원본 촬영에서 반복 음소를 확인한 곡은 `export --profile`과
`--repeat-join-evidence`를 사용합니다. 이 JSON의 `schema`는 `sifac-lip-repeat-evidence/1`이며,
`lyricsSha256`, `performerId`, `captureSha256`, `joins`가 필요합니다. `joins` 항목마다
`sourceShape`, 오른쪽 원본 큐의 `sourceFrame`, `easeOutEnd`, `easeInStart`를 기록합니다.
끝점 값은 0~1이며, 연속 모프 얼굴의 관측 결과로 정합니다. 둘 중 한 옵션으로 만든
`sifac-lip-plan/3`에는 최대 0.10초 전환이 함께 포함됩니다. Rina 보드처럼 입 모양을
단계별로 표시하는 얼굴은 별도의 변환이 필요합니다.

SIFAS 대상 얼굴에 작은 `I` 전용 포즈가 없으면 원본 SIFAC 얼굴의 열린 정도를 재서
기본 `I` 포즈에 반영할 수 있습니다. 원본 얼굴 메시에서 위·아래 입술 중앙 정점의
번호를 확인한 뒤 `sifac_lip_geometry.py`로 측정합니다. 예를 들어 검증한 니코 얼굴은
`Nico_face` 메시의 위 679번과 아래 1820번을 사용합니다.

```bash
python3 tools/sifac_lip_geometry.py "$source_head_bmarc" --performer 9 \
  --mesh Nico_face --upper-vertex 679 --lower-vertex 1820 --output nico-mouth.json
```

`export --small-i-geometry nico-mouth.json`을 지정하면 작은 `I`의 중앙 입술 간격이
원본의 상대 비율에 가깝도록 기본 `I` 강도를 조정합니다. 같은 곡에서 이미 대응되는
순정 강도가 있으면 그 값을 사용합니다.

Elichika의 `prepare_sifac_solo_timeline.py`에
`--lip-plan lip-plan.json`을 넘기면 원본의 음소 배치와 재생 타이밍을 유지하면서
선택한 강도와 전환을 네이티브 타임라인에 기록합니다. 비교와 내보내기에는 립싱크 계획을
지원하는 SIFAS ModTools가 필요합니다.

### 게임에 넣기 — 설치 (`sifac_bundle_install.py`)

수정한 번들을 그냥 덮어써도 게임은 안 받습니다. SIFAS는 KLab의 **Octo** 에셋
시스템을 써서, DB(매니페스트)에 각 팩의 **size·md5**(·crc)가 들어 있고, 파일이
DB와 다르면 **손상**으로 보고 원본을 다시 받습니다. 그래서 설치는 두 단계:

1. **배치** — 새 번들을 게임이 두는 위치에 팩 이름(예: `mvjubr_0`)으로 둡니다.
2. **DB 갱신** — Octo DB의 그 팩 행을 새 size·md5(·crc)로 고쳐, 무결성 검사를
   통과시킵니다.

이 도구는 스키마 없이도 확실한 부분을 해 줍니다:

```bash
# 1) 새 번들의 무결성 값 — DB에 써 넣을 size·md5·crc (+ 내부 CAB 이름)
python3 sifac_bundle_install.py --info mvjubr_0__0510Daring.unity

# 2) Octo DB(SQLite)에서 팩 행 찾기 — 어떤 테이블/열에 들어있는지
python3 sifac_bundle_install.py --scan-db octo.db --find mvjubr_0

# 3) 행 갱신 (스키마 확인 후; 기본 dry-run, 실제 쓰기는 --apply)
python3 sifac_bundle_install.py --patch-db octo.db --bundle mvjubr_0__0510Daring.unity \
    --table assetbundle --name-col name --name mvjubr_0 \
    --size-col size --md5-col md5 --crc-col crc --apply
```

> **필요:** 정확한 패치를 켜려면 **당신 클라이언트의 Octo DB(매니페스트) 샘플**이
> 필요합니다(번들 때와 같은 방식). `--scan-db` 결과를 주시면 테이블·열을 고정하고
> 읽기-검증까지 붙입니다. Octo DB가 암호화/난독화돼 있으면 그 복호 단계도 추가합니다.

> **English:** A modded bundle won't load until the game's **Octo** database
> agrees with it: Octo stores each pack's size/md5(/crc), and a mismatch makes
> the client re-download the original. `sifac_bundle_install.py --info` prints
> the exact size/md5/crc (and internal CAB name) to write; `--scan-db` finds the
> pack's row in the SQLite Octo db; `--patch-db` updates it (dry-run unless
> `--apply`). Share a sample Octo db and the patch step is pinned to your
> client's schema and validated by reading the row back.

### (참고) 옛 방식 — Noesis 에서 열기

풀린 `.bmarc`/`.btx`는 이 저장소의 Noesis 플러그인
(`plugins/python/fmt_Blade_bmarc.py`)으로도 열 수 있습니다. 모션(`mot_*`)은
같은 폴더의 모델과 함께 로드해야 본에 적용됩니다. VMD(MMD) 내보내기에는 vmd
모듈이 필요합니다: <https://github.com/h-kidd/noesis-vmd>

---

## 콘텐츠 프리셋에 대해

`--preset` 은 QuickBMS `-f` 필터로 **아카이브 내부에서** 어떤 파일을
뽑을지 고릅니다. SIFAC은 모션을 `mot_*` 로, mdl/tex/mot 를
`.bmarc/.btx/.bmarc` 로 만듭니다. 기본 프리셋은 보편적인 값이며,
필요하면 `sifac_extract.py` 상단 `PRESET_CONTENT_FILTERS` 에서 자유롭게
수정하거나 `-f` 로 직접 지정하세요.

| 프리셋 | 필터 |
|--------|------|
| `all` | (필터 없음) |
| `models` | `{}.bmarc;{}.btx;{}.pac;{}.shp;{}.shg;!{}mot_{}` |
| `live` | `{}mot_{};{}.bscam;{}.efx;{}.efxa` |
| `textures` | `{}.btx;{}.pac` |

---

## 문제 해결 (Troubleshooting)

- **`Tkinter is not available`** — Tk 포함 Python을 설치하세요
  (python.org 설치본 또는 `brew install python-tk`).
- **`quickbms ... NOT FOUND`** — `build_quickbms_macos.sh` 로 빌드하거나
  GUI의 **찾기…** 로 직접 지정. `--check` 로 감지 상태 확인.
- **빌드 실패** — Xcode CLT 설치(`xcode-select --install`) 후 재시도.
  스크립트가 64비트(SSL 비활성)로 자동 재시도합니다.
- **일부 파일 실패** — 손상/암호화/비표준 파일일 수 있습니다.
  `-v` 로 자세한 로그를 확인하세요. 나머지 파일 처리는 계속됩니다.

---

*요구사항: Python 3.8+ (표준 라이브러리만 사용, 추가 설치 불필요).
Windows에서는 `run_windows.bat`, 그 외에는 `python3 sifac_gui.py`.*
