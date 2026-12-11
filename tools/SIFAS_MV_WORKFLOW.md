# SIFAC MV를 SIFAS 원본 엔진에 이식하기

이 저장소의 Python 도구로 SIFAC 원본 데이터를 읽고, SIFAS 모델에 맞춘
댄스 AnimationClip과 원본 엔진용 Timeline UnityFS를 만듭니다. 무대 큐는
원본 프레임과 파일 해시를 포함한 보고서로 남깁니다. 무대·소품 번들 조립,
게임 카탈로그 등록과 `.sifasmv` 설치 검증은 ModTools와 Elichika에서 이어갑니다.

## 1. 원본 파일과 시간 기준 정하기

- 곡별로 SIFAC의 음원 AWB, 댄스 `mot_*.bmarc`, 원래 그 모션을 구동하던
  `mod_*.bmarc`, BSCAM, 가사 BTLB, 캐릭터와 무대 BTLB를 확보합니다.
  표정용 공통 프리셋과 캐릭터 PAC, 무대 GMK·LGT·LSB, 소품과 보조 모션도
  사용 여부를 확인합니다. 원본 영상이 있으면 같은 의상·배경의 장면을 대조합니다.
- 실제로 패키징할 음원의 **채널당 샘플 수와 샘플레이트**로 재생 시간을
  계산합니다. 음원을 다른 레이트로 변환하면 변환 후 샘플 수를 사용합니다.
- 음원 시작과 일치하는 댄스 시작 프레임, 카메라 시작 프레임, 가사·표정
  이벤트의 선행 시간(ms)을 각각 측정합니다. BSCAM 컷 경계와 원본 영상의
  대응 프레임을 확인하고, 시작과 끝을 모두 대조합니다. 무대 BTLB의 원본
  큐도 같은 영상에서 이벤트별로 대조합니다.
- 같은 제목의 SIFAS Daily Live 음원은 편집 길이와 구간 순서가 다를 수
  있습니다. SIFAC MV에는 SIFAC 음원을 사용합니다. Daily Live용 편집본이
  필요하면 같은 구절과 박자를 구간별로 짝짓고 경계를 직접 확인합니다.
  재생 시간에 맞춰 원본 모션 전체를 일괄 가속하면 동작과 컷 타이밍이 어긋납니다.

| 검증 사례 | 패키징한 음원 | SIFAC 댄스·카메라 시작 | 가사·표정 선행 시간 |
| --- | --- | --- | --- |
| 0540 まほうつかいはじめました！ | 110.700초 | 749 | 2,400 ms |
| 0550 Someday of my life | 5,090,015 샘플 / 44,100 Hz | 600 | 3,664 ms |

## 2. SIFAS 모델 기준으로 댄스 굽기

원본 SIFAC 휴지 자세와 대상 SIFAS 의상·멤버 리그의 휴지 자세를 각각
사용합니다. 캐릭터만 같아도 다른 모델이나 다른 좌표계로 만들어진 FBX를
섞으면 팔·무릎·손가락 방향이 바뀔 수 있습니다. SIFAS 템플릿에서 대상
AnimationClip의 실제 Transform 경로와 본 이름을 확인합니다. 예제의
`sifas-rig.json`은 대상 의상에서 읽은 본 계층과 휴지 자세입니다.
번들 내보내기에는 UnityPy와 Blender의 Python 환경이 필요합니다.

```bash
python3 tools/sifas_avatar_rig.py --model stock-member.unity3d --out sifas-rig.json

blender -b --python tools/sifac_anim_retarget.py -- \
  --sifac mot_01_honoka_0550_SML.bmarc --source-rest mod_01_honoka.bmarc \
  --skeleton sifas-rig.json --start 600 --audio-samples 5090015 --audio-rate 44100 \
  --format unity --bundle-template stock-body.unity3d \
  --bundle-target stockBodyClip --out converted-body.unity3d
```

여러 곡을 처리하려면 `--batch`, `--models-dir`, `--profiles`,
`--song-clocks`를 사용합니다. `--plan-only`로 원본 모델 매칭, 유효 본,
프레임 범위를 먼저 검사합니다. `--song-clocks`는 예를 들어
`{"0550":{"start":600,"audio_samples":5090015,"audio_rate":44100}}`입니다.
시간 계산 결과가 프레임 사이에 있으면 보간에 필요한 다음 키까지 내보냅니다.
여러 출연자가 같은 무대 좌표를 사용하는 곡은 `--source-stage-placement`를 지정합니다.
출연자별 시작 위치와 깊이를 유지하고, 첫 프레임에서 앉아 있다면 해당 높이를 보존합니다.
게임 번들은 순정 동작과 마찬가지로 `Reference/Move`에 수평 이동을,
그 아래 `Hips_Position`에 골반 높이를 저장합니다. 이 분리는 이 옵션이 없어도
모든 루트 모션에 기본으로 적용됩니다. 의상의 노드 스케일은 `Move`의 크기를
바꾸므로 `Hips_Position`에 수평 이동을 두면 캐릭터마다 이동 거리가 달라집니다.
`sifac_anim_to_bundle.py`는 그런 클립을 거부합니다
(`nodescale_safe.py` 검사, 옛 형태는 `--legacy-hips-position-travel`). 번들에 쓴 이동은
리타깃한 원본 골반 위치와 프레임마다 다시 비교하므로, 한 캐릭터의 값으로 나눈 이동은
`Move`에 있어도 거부됩니다. 원본 무대와 카메라에도
같은 좌표 변환을 적용해야 합니다. 0340에서 세 출연자의 이 동작을
128.200020833초 음원과 같은 구간으로 구워 원본 좌표와 다시 대조했습니다.
0340 우미 동작의 `Umi_mode_mof_root`는 원본 리그의
`Umi_model_mof_root`에 연결합니다. 이름을 해석한 뒤 같은 본에 여러
트랙이 겹치면 검사에서 중단합니다.

FBX는 편집과 교차 검사용으로도 내보낼 수 있습니다. 게임용으로는 BMARC에서
직접 Unity 번들을 굽고, 저장한 번들의 경로 해시와 샘플을 재검사합니다.
쇄골은 양쪽 골반의 방향을 기준으로 휴지 자세의 전후 방향을 먼저 맞춥니다.
그 위에 SIFAC의 시간별 쇄골 회전량을 SIFAS 휴지 자세 기준으로 적용합니다.
상완·전완·손목의 방향은 원본 동작을 따라갑니다. 0540에서 두 리그의
쇄골 휴지 각도는 약 28° 차이 났고, 원본 방향을 그대로 사용한 결과는
팔 시작점이 원본보다 양쪽 모두 약 3cm 높았습니다. 쇄골을 바로잡으면 손의
방향을 유지해도 손 위치가 달라집니다. 저동작 구간과 팔을 드는 구간에서
목 기준 어깨 높이, 손 위치와 움직임, 소품 접점을 확인합니다.
팔꿈치·손목 롤 본, 확성기를 쥔 손가락과 반대 손, 골반과 무릎, 정지 상태와
동작 중의 치마도 봅니다. 소품은 손에 연결된 본, 스킨, 끈의 보조 모션이나
스윙 본, 재질과 컬링을 개별적으로 확인합니다.

## 3. 립싱크와 표정 계획 만들기

ModTools 체크아웃이 필요합니다. 시선 및 유지형 눈 포즈는 아래 변경을
포함한 버전에서 작업합니다.
[ModTools 85567859](https://github.com/tagundo/SIFAS-MODDING-HELPING-TOOLS/commit/85567859f9a6fc0ee8a461d097f4d1f009a0a115)

가사 타임라인은 원본 캐스트의 개인 트랙을 우선합니다. 트랙 번호와 원본
멤버 ID가 다르면 `--lyric-lane`으로 지정합니다. 같은 곡·같은 멤버의 SIFAS
타임라인이 있으면 `sifac_lip_sync.py compare`로 음소별 구간과 세기를
대응시킵니다. 새 곡이면 여러 곡 쌍을 `calibrate --pair …`로 비교하고,
곡 단위로 남겨둔 표본에서 오차와 멤버별 커버리지를 확인합니다. 입을 닫는
정도, 짧은 음소, 같은 모음 사이의 재개방은 별도 근거가 필요합니다.
0550 검증에서는 55곡의 대응 자료를 이용한 프로필을 썼습니다. 프로필은
사용한 원본 곡 ID와 검증 시 계산한 값을 출력합니다.
`--repeat-joins`는 같은 연속형 블렌드셰이프의 측정 근거가 있을 때 사용합니다.
리나 보드처럼 입 전환 방식이 다른 경우 같은 규칙을 적용하지 않습니다.

```bash
python3 tools/sifac_lip_sync.py export --modtools ../SIFAS-MODDING-HELPING-TOOLS \
  --lyrics score_lyrics.btlb --profile paired-profile.json --stock-fades \
  --performer-id 1 --audio-lead-ms 3664 --duration 115.41984126984127 \
  --output lips-01.json
```

캐릭터 BTLB의 눈 깜빡임, 윙크, 유지형 눈, 시선 명령은 대상 멤버의
얼굴 뱅크에서 확인한 눈 포즈 인덱스를 사용합니다. 리타겟의 멤버 번호와
Timeline의 `MemberN` 슬롯은 별개로 기록합니다. 검증된 눈 인덱스가
없으면 `--eye`, `--face-bank`, `--face-motions`를 생략해 시선만
이식하고 빠진 눈·표정 명령을 보고서에서 확인합니다.

```bash
python3 tools/sifac_face_sync.py export --modtools ../SIFAS-MODDING-HELPING-TOOLS \
  --timeline scene_chara.btlb --presets character_common.pac --performer-id 1 \
  --audio-lead-ms 3664 --duration 115.41984126984127 --output face-01.json
```

0540 니코에서만 검증한 눈 매핑은 `--eye 100 1 --eye 104 12 --eye 105 13
--eye 115 1 --eye 125 5`입니다. 이 경우 `--face-motions c09.pac`와
검증에 사용한 `--face-bank` 식별자를 함께 지정합니다. 0540은 일반
깜빡임 6개, 유지형 눈 26개, 시선 구간 19개를 구워 네이티브 재생에서
네 가지 눈 상태를 확인했습니다. 일부 프리셋에는 구워진 눈과 함께 미이식
눈썹이 남습니다. 부분 감김, 눈 강도, 눈물, 눈 설정, 일부 시선 방향도
보고서에 남습니다. 시선 명령의 활성 시점 검증과 동공의 각도·전환 속도
검증은 각각 필요합니다. 표정 계획의 미이식 명령에는 원본 값이 들어갑니다.
type 17·21·22 값 이름이 `playbackRate`, `speed`로 바뀌기 전에 내보낸 계획은
검증에서 거부되므로 다시 내보냅니다.

## 4. 카메라·입·표정을 같은 Timeline에 합치기

아래 계획에서 상대 경로는 JSON 파일 기준입니다. 대상은 ModTools에서 읽을
수 있는 복호화한 SIFAS Timeline UnityFS입니다. `template_sha256`을
추가하면 확인한 대상 템플릿과 바이트가 달라졌을 때 적용이 중단됩니다.
카메라는 BSCAM에서 직접 가져오므로 컷을 가로지르는 보간을 피합니다.
`CameraMotion`과 `CameraOffset`이 같은 메인 카메라에 연결된 템플릿은
메인 모션을 교체하고 템플릿의 오프셋 트랙을 음소거합니다. 내보낸 파일을
다시 읽어 오프셋 클립과 트랙 연결은 보존됐는지 확인합니다.
기본 카메라 축과 FOV 설정은 0540·0550에 사용한 조합입니다. 다른 소스는
영상과 대조하고 필요하면 `axes`, `forward`, `fov`, `aspect`,
`meters_per_unit`을 명시합니다.

```json
{
  "schema": "sifac-native-timeline-port/1",
  "song_id": "0550",
  "clock": {"audio_samples": 5090015, "audio_rate": 44100, "audio_lead_ms": 3664},
  "camera": {"source": "camera.bscam", "start_frame": 600},
  "performers": [{
    "source_member": 1,
    "native_slot": 1,
    "lips": {"lyrics": "score_lyrics.btlb", "plan": "lips-01.json"},
    "face": {"timeline": "scene_chara.btlb", "presets": "character_common.pac", "plan": "face-01.json"}
  }],
  "stage": {"mode": "stock", "timeline": "scene_stage.btlb"}
}
```

눈 포즈를 포함한 계획이면 `face`에 `face_motions` 경로를 넣습니다.
`performers`에는 실제 캐스트별로 행을 추가하고, 가사 계획에서 따로
지정한 트랙이 있으면 `lips.lyrics_lane`에 같은 번호를 넣습니다.
무대를 이식하는 경우 `stage.mode`는 `port`이며, `gimmicks`,
`lighting`, `laser`, `props`에 해당하는 원본 파일이 있으면 지정합니다.

```bash
python3 tools/sifac_port_timeline.py --modtools ../SIFAS-MODDING-HELPING-TOOLS \
  --plan port.json --timeline stock-timeline.unity3d --output rebuilt-timeline
```

`timeline.unity3d`와 `receipt.json`이 새 폴더에 생성됩니다. 출력은
다시 읽어서 바뀐 트랙과 카메라·입 큐 수를 확인합니다. 남아 있는 다른
활성 카메라 트랙도 보고서에 표시됩니다. 원본 시선·표정 파일과 음원
시간이 다르거나 얼굴 계획이 편집돼 있으면 중단합니다. 실제 0550 자료로
카메라 57샷, 입 큐 210개와 그중 세기 변화 37개, 시선 32개를 저장 후 다시
확인했습니다. 이때 해당 멤버의 음소거된 시선 트랙을 원본 큐로 교체하고
활성화했으며, 다른 멤버의 트랙은 건드리지 않았습니다.
카메라 끝은 60 Hz 프레임 경계에서 음원보다 약 3.2 ms 앞입니다.
0540에서는 카메라 50샷, 입 큐 208개, 눈 큐 32개, 시선 구간 19개를
같은 명령으로 읽어 확인했습니다. 이 검사는 저장된 타임라인을 대상으로 합니다.

대상 템플릿에는 선택한 멤버의 네이티브 입·눈·시선 트랙과 필요한
클립 슬롯이 있어야 합니다. 대상 얼굴 부품이나 본에서 포즈를 지원하는지도
미리 확인합니다. 도구의 처리 범위를 넘는 큐는 `unmapped`에 남습니다.

## 5. 출연자 조명 연결하기

새 팩을 조립할 때 `build_mv_song_pack.py`에 원본 `--stage-pac`과 실제
음원 `--duration`을 넘깁니다. 가져온 무대의 출연자 조명을 읽고, SIFAS
템플릿의 림라이트와 스포트라이트 트랙을 재생 그래프에서 분리합니다.
최고 그래픽에서는 게임이 템플릿 트랙의 `m_Muted`를 다시 계산하므로
트랙 연결을 끊어야 합니다. [Elichika 조명 도구](https://github.com/tagundo/elichika/tree/codex/sifac-stock-color-lighting-workflow/qa/native-mv/server)

이미 조립한 Timeline의 조명과 의상 번들만 다시 만들려면 같은 음원
계획과 출연자별 순정 Android UnityFS를 사용합니다.

```bash
python3 tools/sifac_port_lighting.py --elichika ../elichika --modtools ../SIFAS-MODDING-HELPING-TOOLS \
  --live-id 93001 --clock-plan port.json --stage-pac st001.pac --timeline timeline.unity3d \
  --member 1 1 400012002 honoka-stock.unity3d \
  --member-wrapper member-wrapper.unity3d --member-main member-main.unity3d --output native-lighting
```

실제 출연자마다 `--member`에 네이티브 슬롯, 멤버 ID, 순정 의상 ID와
모델을 지정합니다. 원본 방향광과 환경광은 순정 `AS/Member`의 Main에
합성합니다. 텍스처·재질 값, 홍조·MatCap·발광 처리, Outline·Depth 패스는
유지하고 네이티브 타임라인의 RGB 배율은 중립으로 맞춥니다. 0540 R27과
0550에서 사용한 경로입니다. `receipt.json`은 실제로 연결한 방향광과
처리 의미를 확인하지 못한 보조 색상 레코드를 기록합니다.

Elichika 3D 무대에서 의상을 자유롭게 바꿀 경우에는 `--shared-directional`로
무대에 공통 셰이더를 연결할 수 있습니다. 일반 SIFAS에 패키지만 설치하는
기본 경로의 방향광은 팩에서 준비한 오리지널 덱 의상에 들어갑니다.

## 6. 무대와 패키지를 원본 엔진에서 검증하기

- `sifac_stage_audit.py` 또는 위 계획의 `stage`가 원본 큐 프레임,
  그룹 선택 명령의 확인된 필드, 미해석 페이로드, 입력 파일 해시를
  남깁니다. 대상 무대는 ModTools에서 조립합니다. 이식하지 않는 구름,
  안개, 레이저, 마이크가 빌려 온 템플릿에서 따라오지 않는지 확인합니다.
  효과 초기화에 필요한 순정 공유 셰이더 의존성은 별도로 유지합니다.
- 폭죽 같은 무대 큐는 곡마다 원본 이벤트 프레임과 스코어 선행 시간을
  넣어 검사합니다. 0550의 두 폭죽은 73.280667초와 87.930667초에 연결했습니다.
  전광판이 단색으로 보이면 원본 텍스처와 그 위의 마스크 재질을 각각 확인합니다.
  0550의 `st001`에서는 로고가 이미 로드돼 있었고, `mon_dotmask_mt`의
  불투명 합성이 투명 픽셀까지 로고 위에 그렸습니다. 마스크의 알파 합성만
  고쳐 원래 로고 텍스처와 무대 오브젝트를 보존했습니다.
  [무대 큐 검증 코드](https://github.com/tagundo/elichika/commit/8ee7ca05dc30ebe37f9eda7729f9e01b574448b8)
- 캐릭터는 SIFAS 모델과 순정 재질을 사용합니다. 환경광과 방향광을
  연결하되, 무대용 발광 재질을 피부·머리 쪽에 적용하거나 얼굴의 기존
  그림자 효과를 덮지 않습니다. 원본 엔진의 3D 모델 보기, 무대에서의
  중립 조명, 실제 장면을 같은 의상·카메라로 대조합니다. 모델과 소품
  밝기, 털의 컬링, 눈·입·시선, 의상 교체를 확인합니다. 피부나 옷이
  탁해지거나 윤곽이 과하게 빛나면 얼굴 확대와 전신에서 같은 프레임을
  잡고 사용 중인 셰이더, TintColor와 림라이트 세기를 함께 읽습니다.
- 같은 네이티브 Timeline과 애셋을 Elichika 3D 무대와 일반 SIFAS에서
  사용해 확인합니다. 새 설치와 기존 MV 덮어쓰기를 둘 다 검사하고, 곡
  선택 화면에서 일반 MV를 시작해 무대·댄스·카메라·음원이 자연 종료까지
  함께 진행되는지 확인합니다. 얼굴 확대, 저동작, 소품, 큰 동작과 조명
  전환을 구간별로 비교합니다. 빌드 보고서의 `native_runtime_verified`는
  실행 검증 없이 활성화되지 않습니다.
- 각 팩에 고유한 곡 ID와 표시 순서를 배정합니다. 서로 별도로 제작한 팩은
  같은 순정 곡을 템플릿으로 사용하면 표시 순서가 충돌할 수 있습니다. 0540과
  0550을 함께 설치하고, 다시 설치했을 때 파일과 데이터베이스에 중복 변경이
  생기지 않는지 확인했습니다. 상급 한 가지 난이도로 등록한 곡은 일반 SIFAS
  검증에서 실제 선택된 난이도를 읽어 확인해야 합니다.
