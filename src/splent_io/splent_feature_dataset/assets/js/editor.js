import tinymce from 'tinymce';
import 'tinymce/icons/default';
import 'tinymce/themes/silver';
import 'tinymce/plugins/lists';
import 'tinymce/plugins/link';

export function initializeTinyMCE() {
  tinymce.init({
    selector: '#dataset_editor',
    plugins: 'lists link',
    toolbar: 'undo redo | bold italic underline | bullist numlist | link removeformat',
    menubar: false,
    branding: false,
    promotion: false,
    license_key: 'gpl',

    base_url: '/dataset/dist',
    skin_url: '/dataset/dist/skins/ui/oxide',
    content_css: false, // TinyMCE's own content stylesheet is left out

    // The editor writes in an iframe of its own, which the page's stylesheets
    // and variables do not reach, so its text takes plain values close to
    // the shell's Bootstrap ones.
    content_style: `
      body {
        font-family: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
        font-size: 0.875rem;
        color: #212529;
        background-color: transparent;
        line-height: 1.5;
      }
      a {
        color: #0d6efd;
        text-decoration: underline;
      }
      ul, ol {
        margin-left: 1rem;
      }
      p {
        margin-bottom: 0.5rem;
      }
    `,

    // No inline styles or custom fonts
    valid_elements: 'p,strong,em,b,i,ul,ol,li,a[href|title|target]',
    invalid_styles: {
      '*': 'color,font,font-size,font-family,background,background-color'
    },
    // Text pasted with formatting does not bring its styles along
    paste_as_text: true,
  });
}
