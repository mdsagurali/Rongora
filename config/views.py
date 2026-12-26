from django.http import HttpResponse


def home(request):
    return HttpResponse("""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RONGORA | Digital Commerce Platform</title>
<style>
*{box-sizing:border-box}
body{margin:0;font-family:Arial,sans-serif;background:#f5f7fb;color:#172033}
nav{background:#111c35;color:white;padding:20px 8%;display:flex;
justify-content:space-between;align-items:center}
.logo{font-size:25px;font-weight:800;letter-spacing:2px}
.nav-label{font-size:13px;color:#cbd5e1}
main{max-width:1000px;margin:75px auto;padding:20px;text-align:center}
.tag{display:inline-block;background:#e0eaff;color:#244c9a;
padding:9px 16px;border-radius:30px;font-size:12px;font-weight:bold}
h1{font-size:52px;margin:24px 0 12px;letter-spacing:-2px}
h1 span{color:#315dcc}
.intro{max-width:650px;margin:0 auto;color:#64748b;
font-size:17px;line-height:1.8}
.cards{display:grid;grid-template-columns:repeat(3,1fr);
gap:18px;margin-top:48px;text-align:left}
.card{background:white;padding:25px;border:1px solid #e5eaf2;
border-radius:14px;text-decoration:none;color:#172033;
transition:.2s}
.card:hover{transform:translateY(-4px);border-color:#315dcc}
.card h3{margin:0 0 10px;font-size:17px}
.card p{margin:0;color:#64748b;font-size:13px;line-height:1.6}
.arrow{display:block;margin-top:20px;color:#315dcc;font-weight:bold}
footer{text-align:center;padding:25px;color:#94a3b8;font-size:12px}
@media(max-width:650px){
main{margin:45px auto}h1{font-size:38px}
.cards{grid-template-columns:1fr}
nav{padding:18px 6%}
}
</style>
</head>
<body>
<nav>
  <div class="logo">RONGORA</div>
  <div class="nav-label">DIGITAL COMMERCE PLATFORM</div>
</nav>
<main>
  <div class="tag">WELCOME TO RONGORA</div>
  <h1>Commerce, <span>Simplified.</span></h1>
  <p class="intro">
    RONGORA is a modern e-commerce platform designed to connect
    customers, vendors and services through one digital experience.
  </p>
  <section class="cards">
    <a class="card" href="/api/docs/">
      <h3>API Documentation</h3>
      <p>Explore API endpoints and test available operations.</p>
      <span class="arrow">Explore API →</span>
    </a>
    <a class="card" href="/admin/">
      <h3>Admin Panel</h3>
      <p>Access the Django administration interface.</p>
      <span class="arrow">Open Admin →</span>
    </a>
    <a class="card" href="/api/schema/">
      <h3>API Schema</h3>
      <p>View or download the OpenAPI specification.</p>
      <span class="arrow">View Schema →</span>
    </a>
  </section>
</main>
<footer>© 2026 RONGORA · Academic Project</footer>
</body>
</html>
    """)
