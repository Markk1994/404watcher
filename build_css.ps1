# Rebuild statického Tailwind CSS (spustiť po každej zmene tried v templates/)
npx -y tailwindcss@3.4.17 -c tailwind.config.js -i tailwind_input.css -o static/css/tailwind.css --minify
