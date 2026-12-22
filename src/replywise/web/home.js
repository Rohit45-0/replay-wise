const examples = {
  routine: ["Workshop location", "Hi! Which room are we meeting in for Thursday’s workshop?", "● Draft ready",
    "Hi Jules, we’re meeting in the Cedar Room on Thursday. See you there!", "From your approved workshop brief"],
  sensitive: ["Change of bank details", "Can you confirm the new bank details for the next payment?", "◈ Needs review",
    "This message asks about a payment. Review it personally in Outlook.", "Held for your decision · no draft created"]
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
  if (p.trial_days) document.getElementById("trial-copy").textContent = "Try one Outlook mailbox for " + p.trial_days + " days. No card required for the trial. Review the subscription price at checkout.";
}).catch(()=>{});
