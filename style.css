const socket = io();

socket.on('video_frame', (data) => {
    document.getElementById('live-stream').src = 'data:image/jpeg;base64,' + data.image;
});

socket.on('door_trigger', (data) => {
    const door = document.getElementById('door');
    const statusText = document.getElementById('status-text');
    const glow = document.getElementById('door-glow');

    if (data.status === 'known') {
        console.log("Opening door for:", data.user);
        statusText.innerText = "AUTHORIZED";
        statusText.style.color = "var(--neon-green)";
        document.getElementById('user-name').innerText = "WELCOME " + data.user.toUpperCase();
        glow.style.backgroundColor = "var(--neon-green)";
        door.classList.add('open');
        document.getElementById('snd-open').play();

        setTimeout(() => {
            door.classList.remove('open');
            document.getElementById('snd-close').play();
            resetUI();
        }, 5000);
    } else {
        statusText.innerText = "INTRUDER ALERT";
        statusText.style.color = "var(--neon-red)";
        glow.style.backgroundColor = "var(--neon-red)";
        document.body.classList.add('emergency-active');
        document.getElementById('snd-alert').play();
        setTimeout(() => document.body.classList.remove('emergency-active'), 3000);
    }
});

// ✅ Redirect to HTML page when known user detected
socket.on('redirect_page', (data) => {
    console.log("Redirecting to page:", data.url);
    setTimeout(() => {
        window.location.href = data.url;  // will go to /workspace.html
    }, 2000);
});

function resetUI() {
    document.getElementById('status-text').innerText = "STANDBY";
    document.getElementById('status-text').style.color = "var(--neon-blue)";
    document.getElementById('door-glow').style.backgroundColor = "var(--neon-blue)";
    document.getElementById('user-name').innerText = "SCANNING FOR SUBJECT...";
}
