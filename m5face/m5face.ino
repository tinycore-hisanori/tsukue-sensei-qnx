// つくえ先生の顔と声 (M5Stack Basic / Gray / M5GO)
// USB シリアル 921600bps で Pi (QNX, /dev/serusb1) とつながる。
//
// Pi -> M5 (テキストは1行1コマンド, UTF-8)
//   F <neutral|happy|sad|doubt|sleepy|angry>   表情
//   S <文字>                                   吹き出し (空なら消す)
//   V <0-255>                                  音量
//   C <0-5>                                    顔の色 (0 しろ/くろ 1 さくら 2 そら 3 もり 4 たいよう 5 ロボ)
//   P                                          生存確認 (返事は H)
//   I                                          版の問い合わせ (返事は I m5face <版> <ビルド日時>)
//   R                                          M5Stack を再起動
//   A <バイト数>\n <生データ>                   声: 16kHz / 16bit / モノラル の PCM。受け取ったら K を返す
// M5 -> Pi
//   R <版>       起動した (起動から3秒は吹き出しにも版を出す)
//   I m5face ..  版 (I への返事)
//   B A|B|C      ボタンが押された
//   H            1秒ごとの心拍
//   K            声のかたまりを1つ受け取って再生待ちに積んだ
//
// ライブラリ: M5Unified, M5Stack-Avatar
// ボード: M5Stack > M5Core

#include <M5Unified.h>
#include <Avatar.h>

using namespace m5avatar;
Avatar avatar;

#define M5FACE_VERSION "2026-12-09b"         // 書き換えたら上げる。Pi のログ (m5_version) と画面で確認できる
static const uint32_t BAUD = 921600;
static const uint32_t RATE = 16000;          // 声のサンプリング周波数
static const int NBUF = 4;                   // 受信バッファの数 (再生中1 + 待ち1 + 受信中1 + 予備1)
static const int BUFBYTES = 4096;            // 1かたまり = 2048サンプル = 0.128秒
static int16_t abuf[NBUF][BUFBYTES / 2];
static uint8_t level[NBUF];                  // かたまりごとの声の大きさ (口の開き用)
static int wbuf = 0;                         // 次に書き込むバッファ

String line;
int aWant = 0, aGot = 0;                     // 受信中の声のバイト数
uint32_t lastBeat = 0, clearAt = 0;
int playingBuf = -1;

void setExpr(const String &e) {
  if (e == "happy") avatar.setExpression(Expression::Happy);
  else if (e == "sad") avatar.setExpression(Expression::Sad);
  else if (e == "doubt") avatar.setExpression(Expression::Doubt);
  else if (e == "sleepy") avatar.setExpression(Expression::Sleepy);
  else if (e == "angry") avatar.setExpression(Expression::Angry);
  else avatar.setExpression(Expression::Neutral);
}

// 顔の色: {顔のパーツ, 背景}
static const uint16_t PALETTE[][2] = {
  {TFT_WHITE, TFT_BLACK},          // 0 しろ/くろ (標準)
  {TFT_BLACK, 0xFDB8},             // 1 さくら
  {TFT_NAVY, 0x9EDD},              // 2 そら
  {TFT_WHITE, 0x2C4A},             // 3 もり
  {0x6180, TFT_YELLOW},            // 4 たいよう
  {TFT_CYAN, 0x0011},              // 5 ロボ
};

void setColor(int n) {
  if (n < 0 || n >= (int)(sizeof PALETTE / sizeof PALETTE[0])) n = 0;
  ColorPalette cp;
  cp.set(COLOR_PRIMARY, PALETTE[n][0]);
  cp.set(COLOR_BACKGROUND, PALETTE[n][1]);
  cp.set(COLOR_BALLOON_FOREGROUND, TFT_BLACK);
  cp.set(COLOR_BALLOON_BACKGROUND, TFT_WHITE);
  avatar.setColorPalette(cp);
}

void handle(const String &cmd) {
  if (cmd.length() == 0) return;
  char c = cmd[0];
  String arg = cmd.length() > 2 ? cmd.substring(2) : "";
  if (c == 'F') setExpr(arg);
  else if (c == 'S') { avatar.setSpeechText(arg.c_str()); clearAt = arg.length() ? millis() + 6000 : 0; }
  else if (c == 'V') M5.Speaker.setVolume(arg.toInt());
  else if (c == 'C') setColor(arg.toInt());
  else if (c == 'P') Serial.println("H");
  else if (c == 'I') Serial.println("I m5face " M5FACE_VERSION " " __DATE__ " " __TIME__);
  else if (c == 'R') { Serial.println("R"); Serial.flush(); delay(50); ESP.restart(); }   // Pi asks for a clean start (speaker stuck etc.)
  else if (c == 'A') {
    aWant = arg.toInt();
    if (aWant <= 0 || aWant > BUFBYTES) aWant = 0;   // 壊れたヘッダは捨てる
    aGot = 0;
  }
}

// かたまりを受け取り終わったら再生待ちに積む (キューが空くまで待つ)
void queueAudio() {
  int n = aWant / 2;
  int16_t *p = abuf[wbuf];
  uint32_t sum = 0;
  for (int i = 0; i < n; i += 8) sum += abs(p[i]);
  level[wbuf] = (uint8_t)min<uint32_t>(255, (sum / (n / 8 + 1)) / 24);
  static uint32_t lastQueued = 0;
  if (!M5.Speaker.isPlaying(0) && lastQueued && millis() - lastQueued < 400)
    Serial.println("U");                              // ran dry mid-sentence: the Pi was late
  lastQueued = millis();
  while (M5.Speaker.isPlaying(0) >= 2) delay(1);     // 0=なし 1=再生中 2=再生中+待ちあり
  M5.Speaker.playRaw(p, n, RATE, false, 1, 0, false);
  playingBuf = wbuf;
  wbuf = (wbuf + 1) % NBUF;
  Serial.println("K");
}

void setup() {
  Serial.setRxBufferSize(16384);
  auto cfg = M5.config();
  cfg.serial_baudrate = BAUD;
  M5.begin(cfg);
  M5.Speaker.begin();
  M5.Speaker.setVolume(160);
  avatar.init();
  avatar.setSpeechFont(&fonts::efontJA_16);
  avatar.setExpression(Expression::Neutral);
  avatar.setSpeechText("v" M5FACE_VERSION);       // 書き込んだ版がひと目でわかる
  clearAt = millis() + 3000;
  Serial.println("R " M5FACE_VERSION);
}

void loop() {
  M5.update();
  if (M5.BtnA.wasPressed()) Serial.println("B A");
  if (M5.BtnB.wasPressed()) Serial.println("B B");
  if (M5.BtnC.wasPressed()) Serial.println("B C");

  while (Serial.available()) {
    if (aWant) {                                       // 声のデータを受信中
      int k = Serial.readBytes((uint8_t *)abuf[wbuf] + aGot, min(aWant - aGot, Serial.available()));
      aGot += k;
      if (aGot >= aWant) { queueAudio(); aWant = 0; break; }   // let the mouth / heartbeat run between packets
      continue;
    }
    char ch = (char)Serial.read();
    if (ch == '\n') { line.trim(); handle(line); line = ""; }
    else if (ch != '\r' && line.length() < 400) line += ch;
  }

  // 口パク: しゃべっている間は声の大きさで口を開く
  if (M5.Speaker.isPlaying(0) && playingBuf >= 0) {
    float r = level[playingBuf] / 255.0f;
    avatar.setMouthOpenRatio(r * (0.6f + 0.4f * ((millis() / 90) % 2)));
  } else {
    avatar.setMouthOpenRatio(0);
  }
  uint32_t now = millis();
  if (clearAt && now > clearAt) { clearAt = 0; avatar.setSpeechText(""); }
  if (now - lastBeat > 1000) { lastBeat = now; Serial.println("H"); }
  delay(1);
}
