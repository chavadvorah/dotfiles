<?xml version="1.0" encoding="UTF-8"?>
<!-- Turns a library document into an HTML table -->
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
    <xsl:output method="html" indent="yes" encoding="UTF-8"/>

    <xsl:template match="/library">
        <html>
            <head><title>{{name}}</title></head>
            <body>
                <table>
                    <tr><th>Title</th><th>Author</th><th>Year</th></tr>
                    <xsl:apply-templates select="book">
                        <xsl:sort select="year" data-type="number"/>
                    </xsl:apply-templates>
                </table>
            </body>
        </html>
    </xsl:template>

    <xsl:template match="book">
        <tr>
            <td><xsl:value-of select="title"/></td>
            <td><xsl:value-of select="author"/></td>
            <td><xsl:value-of select="year"/></td>
        </tr>
    </xsl:template>
</xsl:stylesheet>
