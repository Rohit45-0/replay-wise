const examples = {
  routine: ["Workshop location", "Hi! Which room are we meeting in for Thursday’s workshop?", "● Draft ready",
    "Hi Jules, we’re meeting in the Cedar Room on Thursday. See you there!", "From your approved workshop brief"],
  sensitive: ["Change of bank details", "Can you confirm the new bank details for the next payment?", "◈ Needs review",
    "This message asks about a payment. Review it in your mailbox.", "Held for your decision · no draft created"]
};
const demo = document.querySelector(".desk");
let current = "routine";
function play(which) {
  current = which;
  ["subject","body","state","result","source"].forEach((field,i) => {
    document.getElementById("sample-" + field).textContent = examples[which][i];
  });
  document.querySelectorAll("[data-example]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.example === which)));
  demo.classList.toggle("held", which === "sensitive");
  demo.classList.remove("animate");
  void demo.offsetWidth;
  demo.classList.add("animate");
}
document.querySelectorAll("[data-example]").forEach(button => button.onclick = () => play(button.dataset.example));
document.getElementById("replay").onclick = () => play(current);
play(current);
fetch("/v1/product").then(r=>r.json()).then(p=>{
  if (p.trial_days) document.getElementById("trial-copy").textContent = "Try one mailbox for " + p.trial_days + " days. No card required for the trial. Review the subscription price at checkout.";
}).catch(()=>{});

document.getElementById("enterprise-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget, status = document.getElementById("enterprise-result");
  const submit = form.querySelector("button[type=submit], button:not([type])");
  submit.disabled = true;
  status.hidden = false; status.textContent = "Sending your request…";
  const fields = new FormData(form);
  try {
    const response = await fetch("/api/enterprise/inquiries", {
      method: "POST", headers: {"Content-Type": "application/json", "X-Replywise-Action": "1"},
      body: JSON.stringify({organization: fields.get("organization"), email: fields.get("email"),
        team_size: Number(fields.get("team_size")), note: fields.get("note"), website: fields.get("website")})
    });
    if (!response.ok) throw new Error(response.status === 429 ? "Please wait before sending another request." : "We could not receive your request. Please try again.");
    form.reset(); status.textContent = "Request received. We’ll contact you about the Enterprise pilot.";
  } catch (error) { status.textContent = error.message; }
  finally { submit.disabled = false; }
});
