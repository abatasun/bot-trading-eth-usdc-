"""ETH accumulator: bot disiplin akumulasi ETH dari USDC.

Tujuan: meningkatkan jumlah ETH dari waktu ke waktu, BUKAN profit dolar.
Tidak pernah menjual ETH. Tidak coba memprediksi harga.

Edge berasal dari struktur, bukan prediksi:
- DCA mingguan menghapus market-timing dari keputusan beli.
- Dip buy mengambil keuntungan dari over-reaction pasar (perilaku
  yang manusia retail biasanya gagal lakukan karena panik).
- "Tidak pernah menjual" menghilangkan keputusan paling sulit dalam
  trading.

Bot ini akan TURUN dalam dolar saat ETH turun. Tujuannya akumulasi ETH,
bukan menjaga nilai dolar. Pastikan ini sesuai tujuan Anda sebelum pakai.
"""
