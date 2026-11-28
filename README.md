# US Market Pulse — 무료 자동 업데이트 공유 사이트 설정 가이드

이 패키지를 무료 **GitHub Pages + GitHub Actions**에 한 번만 올려두면, 누구나 접속할 수 있는 공유용 URL이 생기고 **매주 화~토 오전 7시 15분(한국시간)**마다 자동으로 최신 종가·VIX·공포탐욕지수·일봉/주봉 RSI 다이버전스가 갱신됩니다.

## 5분 설정 방법

1. **[GitHub](https://github.com/) 무료 가입 및 로그인**
2. 우측 상단 `+` → **New repository** 클릭
   - Repository name: 예) `us-market-pulse`
   - **Public** 선택 후 **Create repository** 클릭
3. **압축 해제한 파일 전체 업로드**
   - `uploading an existing file` 클릭 후 압축을 푼 폴더 안의 모든 파일(`index.html`, `requirements.txt`, `data/latest.json`, `scripts/update_data.py`, `.github/workflows/daily-update.yml`)을 업로드하고 **Commit changes** 클릭
   - *(주의: `.github` 폴더가 숨김 폴더로 안 보일 경우, 파일 탐색기에서 "숨긴 항목 보기"를 켜고 같이 올려주세요.)*
4. **GitHub Pages 켜기 (공유 링크 생성)**
   - 저장소 상단 **Settings** → 좌측 **Pages** → Branch를 **`main`** / `/ (root)`로 선택 후 **Save**
   - 1~2분 뒤 `https://<본인GitHub아이디>.github.io/us-market-pulse/` 주소가 생성됩니다. 이 링크를 다른 사람에게 공유하면 됩니다.
5. **자동 업데이트 첫 테스트**
   - 저장소 상단 **Actions** 탭 → 좌측 `Daily US Market Pulse Update` → **Run workflow** 버튼을 한 번 눌러 정상 작동하는지 바로 테스트할 수 있습니다.

## 참고 사항
- 실시간 시세(TradingView 위젯)는 방문자가 페이지를 열 때마다 실시간으로 표시됩니다.
- 종가·거래량·VIX·일봉/주봉 RSI 다이버전스는 `yfinance`로, 공포탐욕지수는 CNN 공개 엔드포인트로 자동 수집됩니다. (선행 PER은 무료 자동 피드가 없어 `data/latest.json`의 기존 값을 유지하며, 필요 시 직접 수정할 수 있습니다.)
