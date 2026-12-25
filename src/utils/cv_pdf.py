import io

from fpdf import FPDF

# font bawaan PDF hanya Latin-1: ganti tanda baca umum agar tidak hilang/error
_CHARS = str.maketrans({"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "•": "-", "…": "...", "\u00a0": " "})

def _t(text: str) -> str:
    return text.translate(_CHARS).encode("latin-1", "replace").decode("latin-1")

def _skills_line(p: dict) -> str:
    groups = {**(p.get("skills") or {}), "Soft Skills": p.get("soft_skills"), "Bahasa": p.get("spoken_languages")}
    return "; ".join(f"{k.replace('_', ' ').title()}: {', '.join(v)}" for k, v in groups.items() if v)

def build_cv_pdf(profile: dict | None = None, name: str = "") -> io.BytesIO:
    """Template CV 1 halaman, 1 kolom (ramah ATS). Dengan `profile` hasil ekstraksi, bagian yang diketahui terisi; sisanya placeholder [..]."""
    p = profile or {}
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(18, 15, 18)
    pdf.add_page()

    def heading(title: str) -> None:
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 6, _t(title.upper()), new_x="LMARGIN", new_y="NEXT")
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(1.5)
        pdf.set_font("Helvetica", "", 10)

    def line(text: str, bold: bool = False, bullet: bool = False) -> None:
        pdf.set_font("Helvetica", "B" if bold else "", 10)
        pdf.multi_cell(0, 5, _t(("- " if bullet else "") + text), new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(0, 9, _t(name.strip() or "[Nama Lengkap]"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    line(f"{p.get('location') or '[Kota, Negara]'} | [Nomor HP] | [Email] | [LinkedIn / Portofolio]")

    heading("Ringkasan Profil")
    line(p.get("headline") or "[2-3 kalimat: profesi, lama pengalaman, keahlian utama, dan posisi yang dituju]")

    heading("Pengalaman Kerja")
    line("[Jabatan] - [Nama Perusahaan] ([Bulan Tahun] - [Bulan Tahun / Sekarang])", bold=True)
    for hint in ("[Pencapaian terukur dengan angka, mis. menurunkan biaya 20%]", "[Tanggung jawab utama]", "[Alat / metode yang dipakai]"):
        line(hint, bullet=True)
    line("[Tambahkan pengalaman lain, urut dari yang terbaru]")

    heading("Pendidikan")
    for edu in p.get("education") or ["[Gelar] [Jurusan] - [Universitas] ([Tahun Masuk] - [Tahun Lulus])"]:
        line(edu)

    heading("Keahlian")
    line(_skills_line(p) or "[Keahlian teknis, alat, bahasa asing, soft skill]")

    heading("Sertifikasi")
    for cert in p.get("certifications") or ["[Nama sertifikasi] - [Penerbit] ([Tahun])"]:
        line(cert)

    bio = io.BytesIO(pdf.output())
    bio.seek(0)
    return bio
